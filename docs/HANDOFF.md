# ExpenseFlow — Handoff

## What it does

ExpenseFlow is a proof-of-concept expense submission and approval API. One journey:

1. Someone submits an expense (`POST /expenses`) with an amount, a 3-letter currency
   code, a description, and who submitted it.
2. The expense is stored as `pending`, with a base-currency amount alongside the
   original (see [FX conversion is stubbed](#fx-conversion-is-stubbed) below).
3. An approver approves or rejects it. Once decided, the expense is terminal.

There's also a `GET /reports/insights` endpoint that asks the Anthropic API to
summarize all recorded expenses into a short natural-language blurb, and an optional
Streamlit front end (`ui/app.py`) that submits/lists expenses and shows that summary.

Full endpoint-by-endpoint reference: [README.md](../README.md#api-reference).
Original design intent / schema rationale: [ARCHITECTURE.md](ARCHITECTURE.md) — note
that document describes a fuller design (live FX rates, `/healthz`, uppercase status
values) than what's actually implemented; treat the code in `app/` as the source of
truth, not that doc.

## How it works

- **Framework**: FastAPI app in `app/main.py`. A `lifespan` hook calls
  `Base.metadata.create_all()` on startup, so the SQLite schema is created
  automatically the first time the app runs — there are no migrations.
- **Storage**: a single SQLite file, `expenseflow.db`, in the project root (path
  configurable via `DATABASE_URL`). One `SessionLocal` per request via the `get_db`
  FastAPI dependency (`app/db.py`).
- **Data model** (`app/models.py`): `Expense` (the core row), `Category` (optional
  tag — no CRUD endpoints exist for it), and `FxRate` (a cache table that's defined
  but currently unused by any code path).
- **Money**: always stored as integer minor units, never floats. See
  [ADR 0001](adr/0001-money-as-integer-minor-units.md).
- **State machine**: `pending -> approved` / `pending -> rejected`, enforced with a
  single conditional `UPDATE ... WHERE status = 'pending'` (`app/routes.py`,
  `_decide`) rather than read-then-write, so two concurrent decisions on the same
  expense can't both succeed — the loser gets `409`.
- **Insights**: `app/insights.py` calls the Anthropic API (model pinned to
  `claude-sonnet-4-6`), asks for strict JSON, validates the shape, retries once, and
  falls back to a fixed message on any failure (missing key, network error, bad
  JSON). This means the endpoint never 500s because of the LLM — it degrades instead.
- **No auth**: `submitted_by` is a free-text field, not an identity. Anyone who can
  reach the API can submit, approve, or reject anything.

### FX conversion is stubbed

`POST /expenses` does **not** actually do currency conversion. In `app/routes.py`,
`amount_base_minor` is set equal to `amount_minor`, `fx_rate` is hardcoded to `"1"`,
and `fx_rate_source` is hardcoded to `"stub"` — regardless of the submitted
`currency`. A submission of `100 USD` is stored as `amount_base_minor = 100` (i.e.
100 paise), which is not a real conversion. If this goes anywhere near real money,
this is the first thing to fix.

## What a deployment engineer needs to know

- **Runtime**: Python, FastAPI served via Uvicorn (`python -m uvicorn app.main:app`).
  No ASGI-server-specific config beyond the default; no gunicorn/worker setup exists
  or is assumed.
- **State lives in one file**: `expenseflow.db` next to the app. There's no separate
  database service to provision for the PoC as shipped. Back up / persist that file
  if you care about the data; there is no migration tooling (no Alembic), so schema
  changes to `app/models.py` need a manual plan for existing databases.
- **Secrets**: `ANTHROPIC_API_KEY` is read directly from the environment in
  `app/insights.py` (via `python-dotenv`'s `load_dotenv()` + `os.environ`), not
  through the `Settings` class. It's optional in the sense that its absence doesn't
  crash the app — `/reports/insights` just returns a fallback message — but it does
  mean the insights feature silently degrades if the key is missing, expired, or
  rate-limited. There's no alerting on that fallback path; it only logs.
- **Config surface** (`app/config.py`, `Settings`): only `DATABASE_URL` is actually
  wired to behavior today (`app/db.py`). `app_name` and `debug` fields exist on
  `Settings` but nothing in the app currently reads them.
- **Ports**: no port is hardcoded in `app/`; it's whatever `uvicorn` is started with
  (default 8000). The optional Streamlit UI (`ui/app.py`) defaults to calling the API
  at `127.0.0.1:8001`, overridable via the `API_BASE` env var — if you deploy the UI
  and API separately, that variable has to point at the real API URL.
- **No health check endpoint** exists (`ARCHITECTURE.md` describes a `/healthz` that
  was never implemented). Load balancer / orchestrator health checks will need to hit
  a real endpoint like `GET /expenses` instead, or one needs to be added.
- **CORS**: not configured at all. If a browser-based client on a different origin
  needs to call this, CORS middleware has to be added.
- **Concurrency**: SQLite is used with `check_same_thread=False`; fine for a PoC and
  low concurrency, but SQLite's write-locking will become a bottleneck under real
  concurrent load — this is not a production database choice as configured.
- **No tests currently exist** in the repo (pytest is a listed dependency but there's
  no `tests/` directory yet), so there's no automated regression coverage to lean on
  before deploying changes.
- **Working-tree hygiene**: as of this writing there is no `.gitignore`, and `.env`
  (which holds the Anthropic key) is untracked but not ignored — a blanket `git add`
  would stage it. Add a `.gitignore` before any commit/push workflow touches this
  repo.
