# PROGRESS

Working rules: read `STATUS_REPORT.md`, this file, and `OPEN_QUESTIONS.md` at the start of every
session; do the next incomplete phase only; branch `phase-N-<name>`; stop when the phase's exit
criteria pass. `STATUS_REPORT.md` is the audit of the starting point and is not edited.

Evidence tags: **[V]** verified by running it here, **[R]** by reading code only, **[U]** could not be
verified in this environment.

## Phase list

| # | Phase | Status | Branch |
|---|---|---|---|
| 0 | Foundations (W2, W3, W20 part, W22, W23) | **Complete on its branch; not merged (nothing is pushed or merged to main)** | `phase-0-foundations` |
| 1 | Safety core (W4, W16, W17) | Not started | |
| 2 | Orchestrator (W15) | Not started | |
| 3 | Ingestion (W5) | Not started | |
| 4 | Documents and classification (W6, W7) | Not started | |
| 5 | Requirements and bid/no-bid (W8, W9) | Not started | |
| 6 | Knowledge base, drafting, pricing (W10-W12) | Not started | |
| 7 | Assembly and submission adapters (W13, W14) | Not started | |
| 8 | Deadlines, notifications, tracking (W18) | Not started | |
| 9 | Frontend (W19) | Not started | |
| 10 | Hardening, CI/CD, docs (W20, W21, W24, W26) | Not started | |

## Phase 0: Foundations

### Exit criteria and evidence

| Criterion | Result | How verified |
|---|---|---|
| Full test suite passes in one process against real Postgres | **222 passed, 4 expected xfails, 0 failed** | **[V]** `pytest -q` against an external PostgreSQL 16.2 + pgvector 0.6.2 via `GOVBID_TEST_DATABASE_URL` (the CI path), and against the embedded server (local path). 84 s. |
| No `sys.modules` mocking; DB never mocked | Enforced | **[V]** `test_hygiene.py` fails the suite if tests touch `sys.modules`, import a Supabase client, or skip via `ImportError`. Every DB test runs on a real database cloned from a migrated template. |
| Lint clean | `ruff check .` clean; `ruff format --check .` clean (94 files) | **[V]** |
| All migrations applied by one runner; idempotent seeds | `python -m govbid.db.migrate up` applies 000-010 + reference seed; second run is a no-op; checksum drift is refused | **[V]** CLI run twice + `status`; `test_migrations.py` (18 tests) |
| Code reconciled with schema | Every table/column the code uses exists; contract tests cover the gates, unique keys, triggers, similarity functions | **[V]** |
| One config source | `govbid/config.py` is the only reader of the environment; `.env.example` and `Settings` must agree | **[V]** `test_hygiene.py` |
| CI green | **Workflow rewritten and every step reproduced locally; the GitHub run itself has not happened** | **[U]** The CI command sequence (ruff check, ruff format --check, migrate up x2, status, pytest) was run locally against an external Postgres and all steps exit 0. Not run: GitHub Actions itself, Python 3.12 (local interpreters are 3.11/3.14), the `docker` job. |

### What changed

* **Database layer.** Direct PostgreSQL via psycopg3 (`govbid/db`), typed repositories (`govbid/repo`), no REST client. `supabase` removed from the dependency tree; Supabase remains a valid *host* for the Postgres.
* **Migrations.** Moved to `govbid/db/migrations`. `000` roles/extension, `005` made idempotent, `009` rewritten (the original `DROP TABLE IF EXISTS` publication syntax is invalid), `010` reconciles schema: gate names, per-gate unique pending approval, stage binding, `applied_at`, `awards.dedupe_key`, `rfp_chunks`, `user_preferences`, reference tables, verification columns, vendor natural key. **Forward-only** (see OPEN_QUESTIONS).
* **Seeds.** Only reference data (NAICS, departments) and one **unverified** company row with just the legal name "Ray's G-contracting Service Corp". The old "Myra AI Inc." profile, past performance and boilerplate templates are no longer seeded; they live under `govbid/tests/fixtures/unverified_dev_seeds/` as unverified sample material.
* **Config.** `LLM_MODEL` has no default and agents refuse to start without it. Embedding width is enforced (1536). Voyage no longer borrows the Anthropic key.
* **Orchestrator.** Rewritten on the repositories. READY has **no** transition (nothing can reach `submitted`). Stage change is compare-and-set. Gated transitions create one idempotent approval and stop. Approval application is one transaction (lock, compare-and-set stage, stamp `applied_at`), so a failed advance does not consume the approval and stale approvals cannot skip a stage. Missing agent = error (the stub pass-through is gone).
* **API.** Routes on the repositories; real health check (503 when DB/migrations are wrong); `POST /bids/ingest` implemented (PDF only, fail-closed); approvals return 404/409 correctly and persist `decided_by`; analytics in SQL; copilot no longer leaks exception text; routers imported directly so a broken module stops startup; JSON logging is valid JSON.
* **Agents/tools.** `BaseAgent` takes model/key from config and writes `agent_logs` on the real columns (raises if the audit write fails). Agent DB tools are now allowlisted (`db_tools.py`): protected tables are unwritable, identifiers validated, params bound, errors raise. **Interim only.**
* **Pipeline.** `data-pipeline/` is now the importable package `govbid.pipeline`. Analytics, embeddings and validation rewritten as SQL; `price_benchmarks` (a materialized view) is refreshed, not upserted. Currency parsing bug fixed (`"$1,234.56 CAD"`).
* **Tests.** 222 tests + 4 strict xfails (see below), all on real Postgres. The old suite's vacuous tests (skip-on-ImportError, `assert callable`, `or ... in (SUCCESS, ERROR)`) were replaced by real ones, not deleted.

### STATUS_REPORT section 6: disposition after Phase 0

Fixed and covered by a test: #1 (READY to SUBMITTED), #2 (gate CHECK), #3 (`bids` table), #7 (duplicate approvals, stage skip), #9 (`resolved_by`), #10 (agent audit columns; audit failure now raises), #13 (health), #14 (awards upsert), #15 (`data_pipeline` import), #16 (migrations 007-009 never applied), #20 (embedding config), #21 (`.env`-only config), #22 (preference leak), #24 (analytics cap), #27 (currency), #28 (seed data), #29 (silent route registration), #31 (approval consumed before advance), #32 (CORS PATCH, env docs).

**Still open, and deliberately not started** (each is a later phase; the first four are the new automated security review's findings):

| STATUS_REPORT # | Item | Phase |
|---|---|---|
| 4 | WhatsApp webhook has no signature check or sender allowlist (still exempt from the API key) | 1 |
| 5 | Agents still share one generic tool set; copilot still holds write tools (strict xfail `test_copilot_has_no_write_tools`). Mitigated, not fixed: protected tables are now unwritable | 1 |
| 6 | Compliance parser fails open on prose-wrapped JSON (strict xfail) | 1 |
| 11, 12 | API open when `API_KEY` unset; rate limits configured but not enforced | 1 |
| 26 | Truncated (`max_tokens`) and iteration-ceiling runs reported as success (two strict xfails) | 1 |
| 8 | Rejections are not applied (bid stays put; no feedback loop) | 2 |
| 17 | Scrapers target awards, not open tenders; no amendments/closing dates | 3 |
| 19 | Ingestion agent pastes whole PDF base64 into the prompt | 4 |
| 18, 25 | Pricing yields $0 without benchmarks; synthetic margin; assembly includes `review` sections, placeholder company name, unverified facts not enforced | 6, 7 |
| 23 | WhatsApp replies still promise "auto-qualify" that does not exist | 1 / 8 |
| 30 | Frontend is still 100% mock data | 9 |

Other open items from section 5 (not Phase 0): no kill switch / dry-run / budgets, no append-only audit, no `.dockerignore`/non-root image, deploy workflow not gated on CI, `README.md` and `CLAUDE.md` still describe the pre-audit state (do not trust them; rewritten in Phase 10).

### Strict xfails (executable specs for Phase 1)

`test_iteration_ceiling_is_an_error`, `test_truncated_response_is_an_error`, `test_prose_wrapped_compliance_json_must_not_pass`, `test_copilot_has_no_write_tools`. `strict=True` makes the suite fail the moment one is fixed, which forces the marker to be removed. `test_hygiene.py` requires every xfail to be strict and carry a reason.

### Deferred / not verified

* **[U]** GitHub Actions run, Python 3.12, and the Docker image build (Docker daemon not running; `docker-compose.yml` dev stack is written but unexecuted).
* **[U]** CanadaBuys HTML selectors have never been checked against the live site; the scraper tests use synthetic HTML and say so. Phase 3 replaces this with the open-data feed.
* **[U]** No real LLM, OpenAI/Voyage, WhatsApp or SMTP call was made; all external services are replaced by explicit fakes.
* `pgserver` (embedded PostgreSQL) is a dev/test dependency in `requirements-dev.txt`; production images install `requirements.txt` only.

### Owner actions needed (see OPEN_QUESTIONS.md)

Set `LLM_MODEL`; supply the business number and other registrations (leave blank until verified); confirm forward-only migrations; confirm scope identifiers (UNSPSC/GSIN list, value ceiling); say whether the WhatsApp channel should exist at all.
