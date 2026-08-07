# ExpenseFlow — Production Gap Audit

Scope: `app/` (the FastAPI service) and its immediate surroundings (`ui/`, `.env`,
repo root) as they exist today, audited against a production bar. Nothing below is
speculative — each gap cites where it lives (or doesn't) in the current code.

Classification:
- **Blocking** — must be closed before this handles real money, real user data, or
  real traffic.
- **Deferrable** — real gap, but reasonable to ship an initial production version
  without it and close it shortly after, with eyes open.

| # | Area | Classification | Rough effort |
|---|---|---|---|
| 1 | Authentication & key rotation | Blocking | Medium (2–5 days) |
| 2 | Input validation | Deferrable (mostly) | Small (1–2 days) |
| 3 | Rate limiting | Blocking | Small–Medium (1–2 days) |
| 4 | Observability & logging | Blocking | Medium (3–5 days) |
| 5 | Error handling | Deferrable (partially) | Small–Medium (2–3 days) |
| 6 | DB migrations & pooling | Blocking | Large (1–2 weeks) |
| 7 | Secrets management | Blocking (leak risk today) | Small now / Medium later |
| 8 | Tests & coverage | Blocking | Medium–Large (~1 week) |
| 9 | Deployment & health checks | Blocking | Medium (3–5 days) |
| 10 | Data privacy for expense data | Blocking (for real PII) | Medium–Large (1+ week) |

---

## 1. Authentication and key rotation

**Gap.** There is no authentication anywhere in the API. `ExpenseCreate.submitted_by`
(`app/schemas.py`) is a free-text string, not an identity — it's whatever the caller
types. Any client that can reach the API can submit an expense as anyone, list every
expense (`GET /expenses`), and approve or reject any expense (`POST
/expenses/{id}/approve|reject`), including ones they didn't submit. There's no
concept of a "submitter" vs "approver" role, so the entire approval workflow — the
one thing this service exists to enforce — has no access control behind it.

The only real secret in the system, `ANTHROPIC_API_KEY`, is read fresh from the
environment on each call to `generate_insight()` (`app/insights.py`), so a `.env`
change takes effect without a restart, but there is no formal rotation process
(no versioned secret, no overlap window, no revocation path).

**Classification: Blocking.** Shipping an approval workflow with no identity behind
"who approved this" and no restriction on who can approve is not viable once this
touches real spend.

**Effort: Medium (2–5 days)** for API-key or JWT auth plus a submitter/approver role
check on the decision endpoints. Rotation process for the Anthropic key is a few
hours once secrets are centralized (see #7).

## 2. Input validation

**Gap.** `ExpenseCreate` already enforces the important money-safety invariants:
`amount_minor` must be a positive int, `currency` must be exactly 3 alphabetic
characters (uppercased). What's missing:

- `currency` isn't checked against the actual ISO-4217 code list — `"ZZZ"` passes
  validation.
- `category_id` isn't verified to reference an existing `Category` row, and SQLite
  foreign-key enforcement isn't turned on (`app/db.py` doesn't set `PRAGMA
  foreign_keys=ON`), so a nonexistent `category_id` is silently accepted and stored.
- `GET /expenses?status=` doesn't validate `status` against the three allowed
  values — an unrecognized value just silently yields an empty list instead of a
  `422`.
- There's no request size / payload limit beyond field `max_length`s, and no
  protection against oversized batch-like abuse (e.g. scripting thousands of
  `POST /expenses`) — that overlaps with rate limiting (#3).

**Classification: Deferrable.** The validation that actually protects money
correctness (positive integer amounts, fixed-format currency strings) is already in
place. The remaining gaps are data-quality issues, not correctness-of-money issues.

**Effort: Small (1–2 days)** — ISO-4217 allow-list validator, enable the SQLite FK
pragma (or validate `category_id` existence in the handler), validate the `status`
query param.

## 3. Rate limiting

**Gap.** There is no rate limiting anywhere — no per-IP, per-key, or global
throttling, and no `slowapi`/gateway-level limiter in `app/main.py`. This matters
twice over: (a) with no auth (#1), there's nothing slowing down abuse of write
endpoints; (b) `GET /reports/insights` makes a real, billed call to the Anthropic API
per request (`app/insights.py`) with no caching and no cap — a client hammering that
endpoint directly translates to uncapped LLM spend and will also start tripping
Anthropic's own rate limits, which just degrades every caller to the fallback
message.

**Classification: Blocking.** The unbounded-cost path on `/reports/insights` alone is
enough to block on — an unauthenticated, unthrottled endpoint that spends real money
per call is a straightforward abuse vector.

**Effort: Small–Medium (1–2 days)** for an in-app limiter (`slowapi`) or an
infra-level one (API gateway / reverse proxy), plus a short cache TTL on the
insights response.

## 4. Observability and logging

**Gap.** `app/insights.py` is the only module that touches `logging` at all
(`logger.warning` / `logger.exception` on malformed model output or API failure), and
nothing in the app calls `logging.basicConfig` or configures a handler/formatter, so
there's no guarantee those records go anywhere useful in production. Beyond that
there is: no request/response logging, no correlation or request IDs, no structured
(JSON) log format, no metrics (request rate, latency, error rate, approve/reject
counts), no tracing, and no error-tracking integration (Sentry or equivalent). The
silent-fallback path in insights (LLM call fails → fixed message returned as if
nothing happened) currently produces a log line and nothing else — no alert, no
counter — so a sustained Anthropic outage would be invisible in production.

**Classification: Blocking.** Without at least structured request logs and error
tracking, diagnosing a production incident means reading source code, not logs.

**Effort: Medium (3–5 days)** — logging config + request-ID middleware, an
error-tracking SDK, and counters/metrics for the insights fallback rate and the
approve/reject/409 rates.

## 5. Error handling

**Gap.** The state-machine error handling that exists is solid: `_decide()` in
`app/routes.py` uses a single conditional `UPDATE ... WHERE status = 'pending'` so
concurrent approve/reject calls can't both win, and correctly surfaces `404` vs
`409`. What's missing:

- No global exception handler — an unhandled exception (e.g. a DB error) falls
  through to Starlette's default handler rather than a consistent JSON error
  envelope the API's clients can rely on.
- No idempotency support on `POST /expenses` — if a client retries a timed-out
  submit (a normal thing for HTTP clients to do), it creates a second, duplicate
  expense row. There's no idempotency key or dedup window.
- Anthropic/API errors in `insights.py` are all folded into one broad
  `except Exception` — sufficient for "don't crash the endpoint," but it can't
  distinguish "bad key" from "rate limited" from "network down" for alerting
  purposes (ties back to #4).

**Classification: Deferrable, partially.** The correctness-critical part (race-safe
state transitions) is already right. The idempotency gap on `POST /expenses` is the
one piece with real money-duplication risk and is closer to blocking than the rest.

**Effort: Small–Medium (2–3 days)** — global exception handler with a consistent
error shape, plus an idempotency key (client-supplied or hash-based) on submission.

## 6. Database migrations and pooling

**Gap.** There is no migration tool (no Alembic, no migration scripts anywhere in
the repo). Schema management is entirely `Base.metadata.create_all()` in
`app/db.py`, called from the FastAPI `lifespan` hook — this only creates tables that
don't yet exist; it never alters an existing table. Any future change to
`app/models.py` (new column, changed constraint, renamed field) has no applied-schema
migration path and no rollback story for a database that already has rows.

On pooling: the engine is a single SQLite file (`expenseflow.db`) opened with
`check_same_thread=False` and SQLAlchemy's default pooling — there's no pool sizing,
no read replica, and fundamentally SQLite is a single-writer, single-file database.
It also means the app can't run as more than one instance sharing state (no shared
network storage), which rules out horizontal scaling and most managed-platform
deployment models as configured today.

**Classification: Blocking.** Any real deployment needs both a forward migration
path for schema changes and a networked database that supports more than one
application instance.

**Effort: Large (1–2 weeks)** — introduce Alembic, move to a networked database
(e.g. Postgres) with proper `SQLAlchemy` pool sizing, write the initial migration
from the current schema, and validate the cutover (including the `CheckConstraint`s
currently relied on for SQLite).

## 7. Secrets management

**Gap.** `ANTHROPIC_API_KEY` lives in a plaintext `.env` file loaded via
`python-dotenv`, read directly from `os.environ` in `app/insights.py` rather than
through the centralized `Settings` class in `app/config.py`. There is currently **no
`.gitignore` in this repository**, and `.env` is untracked but not excluded — a
routine `git add -A` / `git add .` would stage and could commit the live key
directly into history. There's no secrets manager (Vault, AWS/GCP secrets store),
no rotation tooling, and no least-privilege scoping on the key.

**Classification: Blocking**, and urgently so for the `.gitignore` gap specifically —
this is an active leak risk right now, independent of any production timeline, not
just a "before production" item. Moving to a real secrets manager is the
production-grade fix but the immediate leak risk should be closed today.

**Effort:** Small, immediate (**hours**) — add `.gitignore` for `.env`/`*.db`, rotate
the key that's already been exposed in the working tree. **Medium (2–3 days)**
separately to integrate a real secrets manager for the production environment.

## 8. Tests and coverage

**Gap.** `pytest` is declared as the test tool in `CLAUDE.md` and installed as a
dependency, but there is no `tests/` directory and zero test files anywhere in the
repo — 0% automated coverage, and no CI configuration to run tests even if they
existed. This is notable specifically because the code that most needs regression
protection — the race-safe approve/reject transition, the money-as-integer
invariants, the insights JSON-validation-and-fallback logic — is exactly the kind of
logic that's easy to silently break with an unrelated change and hard to catch by
inspection.

**Classification: Blocking.** Shipping money-handling and state-transition logic
with no tests and no CI gate is a direct regression risk.

**Effort: Medium–Large (~1 week)** — schema/validation unit tests, an integration
suite covering the full submit → approve/reject lifecycle including the `409`
double-decision case, a concurrency test for `_decide()`, insights fallback-path
tests (mocking the Anthropic client), and CI wiring to run them on every change.

## 9. Deployment and health checks

**Gap.** There is no Dockerfile, no CI/CD pipeline, and no health-check endpoint —
`docs/ARCHITECTURE.md` describes a planned `GET /healthz` that was never
implemented, so an orchestrator or load balancer has nothing purpose-built to poll
(it would have to abuse `GET /expenses` instead). There's no readiness vs. liveness
distinction, no graceful-shutdown handling beyond FastAPI's defaults, no
environment-tiered configuration (dev/staging/prod), and the documented run command
(`uvicorn --reload`) is a development invocation, not a production one (no worker
count, no process manager, no restart policy).

**Classification: Blocking.** None of the mechanics needed to actually deploy and
keep this running (containerization, health probes, a real process manager) exist
yet.

**Effort: Medium (3–5 days)** — Dockerfile, a real `/healthz` (including an FX/DB
reachability check now that `FxRate` exists as scaffolding), basic CI/CD
(build → test → deploy), and a production process manager (e.g. multiple Uvicorn
workers behind gunicorn or equivalent).

## 10. Data privacy for expense data

**Gap.** `Expense` rows carry `submitted_by` (a free-text identity) and
`description` (free text describing what was purchased) — both potentially
sensitive, and both stored in a plain, unencrypted SQLite file on disk with no
encryption at rest. Any caller with API access can read every expense via
`GET /expenses` — there's no per-user scoping ("only my expenses"), which is really
the same root cause as #1 (no auth/identity) but with a data-exposure angle: it's
not just "who can approve," it's "who can see whose spending." There's also no data
retention or deletion policy, no audit trail of who read or exported expense data,
and no anonymization/redaction path — none of which is unusual for a PoC, but all of
which matter as soon as real employee financial data is involved.

**Classification: Blocking**, for any deployment that stores real (non-test)
expense data tied to real people — the combination of no access scoping and no
encryption at rest is the core issue.

**Effort: Medium–Large (1+ week)** — encryption at rest (DB- or disk-level),
per-user access scoping built on top of the auth work in #1, a retention/deletion
policy and its enforcement, and audit logging for reads/exports of expense data.
