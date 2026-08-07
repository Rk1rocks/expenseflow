# ExpenseFlow

A small expense submission and approval API. Proof-of-concept, not production.

## What it does

One user journey, three steps:

1. **Submit** an expense (`POST /expenses`) in any 3-letter currency code.
2. It's **normalised to a base amount** and stored alongside the original (currently a
   stubbed 1:1 conversion — see [FX conversion status](#fx-conversion-status)).
3. An approver **approves or rejects** it (`POST /expenses/{id}/approve|reject`). Once
   decided, an expense is terminal — a second decision gets `409 Conflict`.

There's also a `GET /reports/insights` endpoint that summarizes all recorded expenses
into a short natural-language spending summary, generated via the Anthropic API.

An optional Streamlit front end (`ui/app.py`) talks to the API over HTTP for submitting
expenses, listing them, and displaying insights.

## Stack

- Python, FastAPI, Uvicorn
- SQLAlchemy ORM on SQLite (file: `expenseflow.db`)
- httpx (used by the Streamlit UI to call the API)
- pydantic v2 / pydantic-settings for request, response, and settings models
- anthropic SDK for the `/reports/insights` endpoint
- pytest for tests
- Streamlit (optional front end in `ui/`)

## Project layout

```
app/
  main.py      FastAPI app + startup (creates tables)
  db.py        engine, session factory, get_db dependency
  config.py    Settings (env / .env)
  models.py    Category, Expense, FxRate ORM models
  schemas.py   pydantic request/response models
  routes.py    all API endpoints
  insights.py  Anthropic-backed spending insight generator
ui/
  app.py       Streamlit front end (optional)
docs/
  ARCHITECTURE.md
```

## Setup on Windows

```bat
:: from the project root
py -3.12 -m venv .venv
.venv\Scripts\activate

python -m pip install --upgrade pip
python -m pip install fastapi uvicorn sqlalchemy httpx pydantic pydantic-settings python-dotenv anthropic pytest streamlit
```

There is no committed `requirements.txt` — the command above installs everything the
code in `app/` and `ui/` actually imports. Re-run `.venv\Scripts\activate` at the start
of every new terminal session.

## Configure `.env`

Create a `.env` file in the project root (never commit it):

```
ANTHROPIC_API_KEY=your-anthropic-api-key-here
DATABASE_URL=sqlite:///./expenseflow.db
```

- `ANTHROPIC_API_KEY` — required for `GET /reports/insights` to return a real,
  model-generated summary. If it's missing or the API call fails, the endpoint doesn't
  error — it returns a fixed fallback message instead.
- `DATABASE_URL` — optional, read by `app/config.py`. Defaults to
  `sqlite:///./expenseflow.db` if not set.

## Run the server

```bat
python -m uvicorn app.main:app --reload
```

The API comes up on `http://127.0.0.1:8000` by default. Tables are created
automatically on startup if they don't already exist.

If you're also running the Streamlit UI, note it defaults to calling the API at
`http://127.0.0.1:8001` (`ui/app.py`, overridable via the `API_BASE` environment
variable), so either start uvicorn with `--port 8001` or set `API_BASE` to match
wherever you run it:

```bat
python -m uvicorn app.main:app --reload --port 8001
streamlit run ui/app.py
```

## Run the tests

```bat
python -m pytest -q
```

## API reference

Money fields are always integer minor units (e.g. paise for INR, cents for USD) —
never floats.

### `POST /expenses`

Submit a new expense. Created with `status="pending"`.

Request body (`ExpenseCreate`):

| Field | Type | Notes |
|---|---|---|
| `description` | string | 1–255 chars |
| `amount_minor` | int | must be > 0 |
| `currency` | string | exactly 3 alphabetic chars, normalised to uppercase |
| `category_id` | int \| null | optional, no validation that the category exists |
| `submitted_by` | string | 1–120 chars, free text (no auth in this PoC) |

Response: `201` with an `ExpenseRead` body (see below).

#### FX conversion status

`amount_base_minor` conversion is currently **stubbed** in `app/routes.py`: it just
mirrors `amount_minor` with `fx_rate="1"` and `fx_rate_source="stub"` regardless of
`currency`. Real FX lookup/caching is not implemented yet.

### `GET /expenses`

List expenses, optionally filtered.

Query params: `status` (optional), `category_id` (optional, int).

Response: `200` with a list of `ExpenseRead`.

### `GET /expenses/{expense_id}`

Fetch one expense by id.

Response: `200` with `ExpenseRead`, or `404` if it doesn't exist.

### `POST /expenses/{expense_id}/approve`

Approve a pending expense.

Request body (`DecisionRequest`, optional): `{ "note": "string up to 255 chars" }`

Response: `200` with `ExpenseRead` (`status="approved"`). `404` if the expense doesn't
exist. `409` if it's already been approved or rejected — decisions only apply to
`pending` expenses, and the check is done with a single conditional `UPDATE` so two
concurrent approve/reject calls can't both succeed.

### `POST /expenses/{expense_id}/reject`

Same as approve, but sets `status="rejected"`. Same request body, same `404`/`409`
rules.

### `GET /reports/insights`

Summarizes every recorded expense (amount, category, status) into a short spending
insight via the Anthropic API.

Response: `200` with `{ "insight": { "summary": "string", "bullets": ["string", "string", "string"] } }`.
If the model call fails or returns something unparsable (after one retry), a fixed
fallback insight is returned instead of an error.

### `ExpenseRead` (shared response shape)

| Field | Type |
|---|---|
| `id` | int |
| `description` | string |
| `amount_minor` | int |
| `currency` | string |
| `amount_base_minor` | int |
| `fx_rate` | string |
| `fx_rate_source` | string |
| `fx_as_of` | datetime |
| `spent_on` | date |
| `status` | `"pending"` \| `"approved"` \| `"rejected"` |
| `decision_note` | string \| null |
| `decided_at` | datetime \| null |
| `created_at` | datetime |
| `category_id` | int \| null |
| `submitted_by` | string |

Note: there is no endpoint to create or list `Category` rows — `category_id` is
accepted on submit but not validated or exposed via any endpoint.
