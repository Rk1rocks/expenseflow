# ExpenseFlow — Architecture

ExpenseFlow is a PoC expense API (FastAPI + SQLAlchemy on SQLite) for one journey:
**submit an expense → normalise it to base currency INR → approve or reject it.**

All money is stored as **integer minor units** (INR paise for base); floats are never used
for money. Amounts are normalised to base **on write**.

### Decisions baked into this design
- **Category:** the scaffolded `Category` table and `Expense.category_id` are kept as an
  optional tag; **no** category endpoints are added (stays within the brief).
- **FX provider:** a generic rate endpoint whose base URL (and optional key) come from env —
  no hardcoded secret, provider swappable.
- **Auth:** none for approve/reject (PoC) — a pure status transition.
- **Module naming:** `app/db.py` (per the CLAUDE.md layout).

---

## 1) SQLite schema

### `expenses`

| Column | Type | Null | Why it exists |
|---|---|---|---|
| `id` | INTEGER PK | no | Surrogate key. |
| `submitted_amount_minor` | INTEGER | no | Original amount in the **submitted** currency's minor units (integer, never float). |
| `submitted_currency` | TEXT(3) | no | ISO-4217 code the user submitted in (e.g. `USD`). Needed to convert and audit. |
| `amount_base_minor` | INTEGER | no | Normalised amount in **INR paise**, computed on write. Core invariant: every stored row has a real base amount. |
| `fx_rate` | TEXT | no | Exact rate (submitted→INR) as a decimal string, so conversion is reproducible. Text/Decimal, not float. |
| `fx_rate_source` | TEXT | no | `live` or `cached` — makes rate **staleness visible** (Edge case 1). |
| `fx_as_of` | DATETIME | no | Timestamp the rate corresponds to (when fetched). |
| `status` | TEXT | no | State machine: `PENDING` (default) → `APPROVED` / `REJECTED`. |
| `description` | TEXT(255) | no | Human description of the expense. |
| `spent_on` | DATE | no | When the money was spent (default today). |
| `category_id` | INTEGER FK→categories.id | yes | Optional tag; reuses existing scaffolding. No endpoints. |
| `decision_note` | TEXT(255) | yes | Optional reason recorded on approve/reject. |
| `decided_at` | DATETIME | yes | When it left `PENDING`; null while pending. Audit trail. |
| `created_at` | DATETIME | no | Row creation (`server_default=now()`). |

Constraints: `CHECK(status IN ('PENDING','APPROVED','REJECTED'))`,
`CHECK(submitted_amount_minor > 0)`, `CHECK(amount_base_minor > 0)`.

### `fx_rates` (last-known-rate cache — backs the FX-down fallback)

| Column | Type | Why |
|---|---|---|
| `quote_currency` | TEXT(3) PK | Non-INR currency; base is always INR. One row per currency (upserted). |
| `rate` | TEXT | Last successfully fetched rate (decimal string). |
| `as_of` | DATETIME | When it was fetched — drives the staleness flag. |

`Category` is retained as scaffolded.

---

## 2) Endpoints

| Method | Path | Request body | Response |
|---|---|---|---|
| `POST` | `/expenses` | `{ submitted_amount_minor:int>0, submitted_currency:str(3), description:str, spent_on?:date, category_id?:int }` | `201` `ExpenseRead` (both amounts, `fx_rate`, `fx_rate_source`, `fx_as_of`, `status=PENDING`). **Conversion happens here — normalise on write.** `503` if FX unavailable and no cached rate. |
| `GET` | `/expenses/{id}` | — | `200` `ExpenseRead`, or `404`. |
| `GET` | `/expenses` | query: `status?`, `limit?`, `offset?` | `200` `list[ExpenseRead]`. |
| `POST` | `/expenses/{id}/approve` | `{ note?:str }` | `200` `ExpenseRead` (`APPROVED`). `404` if missing. **`409` if not `PENDING`.** |
| `POST` | `/expenses/{id}/reject` | `{ note?:str }` | `200` `ExpenseRead` (`REJECTED`). `404` / **`409`** same rules. |
| `GET` | `/healthz` | — | `200` `{status, fx_reachable}` — liveness + FX probe. |

---

## 3) File layout

| File | Responsibility |
|---|---|
| `app/main.py` | FastAPI app; lifespan startup calls `Base.metadata.create_all`; includes the router; wires settings. |
| `app/db.py` | Engine / `SessionLocal` / `Base` / `get_db` dependency. |
| `app/models.py` | `Category` (keep) + `Expense` (per schema above) + `FxRate` cache model. |
| `app/schemas.py` | `ExpenseCreate`, `ExpenseRead`, `DecisionRequest` (optional `note`). Amounts are ints; `from_attributes=True`. |
| `app/routes.py` | `APIRouter` with the endpoints; submit orchestrates FX conversion; approve/reject enforce the state machine. |
| `app/fx.py` | httpx client: `get_rate(currency) -> (Decimal, source, as_of)` and `convert_to_base_minor(...)` using `Decimal` + ISO-4217 exponents. Owns cache read/write. |
| `app/config.py` | Settings incl. `fx_base_url`, `fx_api_key` (optional), `fx_timeout_seconds`; `.env` / `get_settings()`. |
| `.env.example` | Documents `DATABASE_URL`, `FX_BASE_URL`, `FX_API_KEY`, `FX_TIMEOUT_SECONDS`. No secrets committed. |
| `tests/` | pytest + `conftest.py`: in-memory SQLite, mocked httpx. |

No new third-party dependencies — new `.py` modules only.

---

## 4) Edge-case decisions

### Edge case 1 — FX API is down when an expense is submitted
`amount_base_minor` is resolved with a **three-tier strategy** in `app/fx.py`:
1. **Live rate** → convert, persist, upsert into `fx_rates`, set `fx_rate_source='live'`.
2. **Live call fails/times out** → fall back to the **last-known cached rate**; persist with
   `fx_rate_source='cached'` and `fx_as_of` = the cached timestamp. The row is valid and the
   response openly flags the rate as stale.
3. **No live rate *and* no cache** → **fail closed: `503`, persist nothing.**

`amount_base_minor` is therefore **always a real converted value, or the request is
rejected** — never fabricated, never null/zero. Staleness is surfaced, not hidden.

### Edge case 2 — Approving an already-approved (or already-rejected) expense
**Not allowed.** `APPROVED`/`REJECTED` are **terminal**; only a `PENDING` expense may
transition. A repeat decision returns **`409 Conflict`** stating the current status.
Enforced via a race-safe **conditional UPDATE**:
`UPDATE ... SET status='APPROVED', decided_at=now() WHERE id=:id AND status='PENDING'` —
0 rows affected → already decided → `409`. This closes the read-then-write race a plain
"SELECT then UPDATE" would leave open.

### Edge case 3 — Currency precision & rounding
Conversion runs entirely with **`Decimal`**: minor→major using the submitted currency's
ISO-4217 exponent (e.g. JPY = 0 decimals, most = 2), multiply by the `Decimal` rate, then
**round half-up to whole INR paise** with an explicit quantize. Invalid currency codes are
rejected at the schema layer (`422`) before any FX call. Result: deterministic, reproducible
integer `amount_base_minor` with no float drift.

---

## Verification
- **pytest** (in-memory SQLite + mocked httpx): submit+convert (`live`); FX-down with seeded
  cache (`cached`); FX-down with empty cache (`503`, no row); approve `PENDING` (`200`) then
  re-approve (`409`); reject; JPY rounding via exact Decimal expectation.
- **Manual:** `python -m uvicorn app.main:app --reload`, then `POST /expenses`,
  `POST /expenses/{id}/approve` twice → second is `409`.
- **Run tests:** `python -m pytest -q`.
