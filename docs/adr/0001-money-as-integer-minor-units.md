# 0001. Store money as integer minor units

## Status

Accepted

## Context

ExpenseFlow stores and compares monetary amounts (submitted expense amounts, and
their base-currency equivalents) throughout the API. We need a representation that:

- doesn't silently lose or fabricate precision when stored, compared, or summed,
- round-trips exactly through SQLite, the SQLAlchemy ORM, and pydantic request/response
  models,
- is easy for API clients to produce and consume without a decimal library.

## Decision

Store every monetary amount as an **integer number of minor units** (e.g. paise for
INR, cents for USD) — `amount_minor` and `amount_base_minor` on `Expense` are both
plain `int` columns. Money is never represented as a `float` anywhere in the schema,
the ORM models, or the request/response schemas. `ExpenseCreate.amount_minor` is
validated as `int, gt=0` at the API boundary, so a client sends `10050` to mean
"100.50 in the major unit," not `100.50`.

## Alternatives considered

- **`float` / `double`**: rejected outright. Binary floating point cannot represent
  most decimal fractions exactly (e.g. `0.1 + 0.2 != 0.3`), so sums and comparisons
  of money would silently drift. This is the single most common source of financial
  bugs and was ruled out without further evaluation.
- **`Decimal` stored as a native decimal/numeric column**: gives exact decimal
  arithmetic and reads naturally as "10.50" instead of "1050," but SQLite has no
  native `DECIMAL` type — it would be stored as text or a float-backed `NUMERIC`
  affinity, pushing the exactness guarantee onto application-level discipline anyway.
  It also requires every layer (ORM, JSON serialization, the eventual FX math) to
  consistently use `Decimal` instead of native ints, which is more surface area for a
  float to sneak back in.
- **String-encoded decimal amounts** (e.g. `"100.50"`): avoids float entirely, but
  pushes parsing/validation and arithmetic onto every consumer, and sorting/comparing
  amounts at the database level (e.g. filtering, `CHECK (amount > 0)`) becomes
  string comparison instead of numeric comparison unless the strings are
  fixed-width and zero-padded.

Integer minor units were chosen because they're natively exact in SQLite (`INTEGER`),
natively exact in Python (`int`), and every layer already in use (SQLAlchemy, pydantic,
JSON) round-trips plain integers without any extra decimal-handling code.

## Consequences

- **Positive**: no floating-point drift is possible; `CheckConstraint("amount_minor >
  0")` and similar constraints work as plain integer comparisons at the storage
  layer; JSON request/response bodies are unambiguous integers with no locale or
  precision surprises.
- **Positive**: arithmetic on amounts (once real FX conversion is implemented) can
  use `Decimal` internally for the rate multiplication and then quantize down to an
  integer minor-unit result, isolating the one place precision actually needs care.
- **Negative**: every amount needs a currency-aware minor-unit exponent to render as
  a human amount (e.g. divide by 100 for INR/USD, but by 1 for JPY, which has no
  minor unit). This project currently only formats INR-style two-decimal amounts
  (see `ui/app.py`'s `_format_rupees`), so a currency with a different exponent would
  render incorrectly today if it reached that code path.
- **Negative**: API clients must convert to/from minor units themselves (e.g. send
  `10050` for "100.50"); this is a minor ergonomic cost and a documented convention
  rather than something the API enforces beyond "must be a positive integer."
- **Negative**: it's a one-way door for existing data — if this were ever changed to
  a different representation, every stored `amount_minor` / `amount_base_minor` value
  would need a currency-aware migration, not just a type change.
