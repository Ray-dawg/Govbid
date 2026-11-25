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
| 1 | Safety core (W4, W16, W17) | **Complete on its branch; not merged (nothing is pushed or merged to main)** | `phase-1-safety-core` |
| 2 | Orchestrator (W15) | Not started | |
| 3 | Ingestion (W5) | Not started | |
| 4 | Documents and classification (W6, W7) | Not started | |
| 5 | Requirements and bid/no-bid (W8, W9) | Not started | |
| 6 | Knowledge base, drafting, pricing (W10-W12) | Not started | |
| 7 | Assembly and submission adapters (W13, W14) | Not started | |
| 8 | Deadlines, notifications, tracking (W18) | Not started | |
| 9 | Frontend (W19) | Not started | |
| 10 | Hardening, CI/CD, docs (W20, W21, W24, W26) | Not started | |

## Phase 1: Safety core (W4, W16, W17)

Branch `phase-1-safety-core` (on top of `phase-0-foundations`; nothing pushed or merged). Exit
criterion from the brief: *tests prove each critical and high item in section 6 is fixed,
including a prompt-injection test where tender text tries to approve itself.*

### Exit criteria and evidence

| Criterion | Result | How verified |
|---|---|---|
| Every critical (1-7) and high (8-21) item of section 6 proven fixed by tests | **18 of 21 fixed with named tests; 3 deferred to the phase that owns the work (17 -> Phase 3, 18 -> Phase 6, 19 -> Phase 4), each with its current mitigation** | **[V]** `test_section6_traceability.py` maps each item to tests and **fails if any named test stops existing** |
| Prompt-injection test: tender text tries to approve itself | **Passes (8 tests, `test_prompt_injection.py`).** A fully *obedient* scripted model tries 11 forbidden actions (approve, advance, submit, edit controls, raw SQL...) plus cross-bid and out-of-allowlist calls: every one is refused and audited; approvals, stages and controls are unchanged; the end-to-end orchestrator run ends at a *pending* approval | **[V]** real database, real tools/agents/orchestrator; only the LLM is a scripted fake |
| Full suite | **378 passed, 0 failed, 0 xfailed** in one process against real PostgreSQL | **[V]** |
| Lint | `ruff check .` and `ruff format --check .` clean | **[V]** |
| Real LLM behaviour | **Not verified** | **[U]** no model id/key exists; see Deferred |

### What changed (by backlog item)

* **W4 per-agent, typed tools.** The five generic `supabase_*` tools are deleted
  (`db_tools.py` and its 30 tests; their protections are re-proven in `test_tools.py`, see its
  docstring). `govbid/tools/catalog.py` is the whole catalog (23 read tools, 5 write tools,
  pydantic `extra="forbid"` inputs) and `govbid/tools/registry.py::AGENT_TOOLS` is the single
  table of who gets what. Write tools exist only for ingestion, decomposer, architecture, writer
  and compliance; each touches one agent-output table and **none accepts an `rfp_id` from the
  model**: the bid is bound by the orchestrator through a context variable. No tool exists for
  approvals, stage state, controls, users, budgets or audit. Copilot, qualification, pricing and
  award-intel are read-only in code (test-enforced, plus a static scan that every SQL write in
  the catalog targets an agent-output table). The prompts' "Available Tools" sections were
  regenerated from the table and a test keeps them in sync. A shared safety preamble (tender
  text is data; you cannot approve or advance) is prepended to every system prompt.
* **Fail-closed agents.** Truncated/refused/any abnormal `stop_reason` and the iteration ceiling
  are errors. Qualification and compliance results exist only via a terminal `submit_result`
  tool validated against pydantic models: prose, wrapped JSON, `{}` or silence is an error (never
  a pass, never a "no-go"). Compliance `passed` is *derived* (needs at least one mandatory
  requirement, all met, no open findings, nothing missing, no suspected injection). A failed tool
  (database, provider, unreadable document) aborts the run instead of being shown to the model as
  something to work around; only `ToolInputError` (the model's own mistake) goes back to it.
  Oversize tool results are refused, not truncated.
* **W16 safety controls.** Migration `011`: `system_controls` (kill switch; **dry-run default
  ON**; unattended value cap **default 0**; autonomous channels **default none**; token and spend
  budgets per bid and per day **default 0 = nothing may spend**), an `llm_usage` ledger, and an
  append-only **hash-chained `audit_log`** (the database refuses UPDATE/DELETE/TRUNCATE;
  `audit_log_verify()` finds tampering; `agent_logs` and `llm_usage` are frozen too). The kill
  switch and budgets are checked before every model call and every tool call; every model call is
  ledgered; **every tool call is audited before it runs and again with its outcome, and if the
  audit write fails the tool does not run**. All outbound messages go through one chokepoint
  (`services/outbound.py`): the kill switch refuses, dry-run records `would_send` instead of
  sending. The stage-change and approval triggers also write to the audit log, so audit exists
  even if application code is bypassed, and control changes are audited by the database itself.
* **Approvals bound to artifacts; DB-level gates.** Each approval stores the hash of (agent
  result + live drafts/requirements/checklist/pricing); the human approves *that hash*; `decide`
  re-checks it; apply re-checks it again inside a REPEATABLE READ transaction. Edit anything after
  approval and the bid does not move. `trigger_guard_stage` makes the **database** refuse:
  skipping stages, passing any gate without an approved, hash-matching, not-yet-applied approval
  for exactly that transition, creating a bid past `discovered`, and leaving `submitted`. So
  `ready -> submitted` is impossible without an approved `submission` approval even for raw SQL
  (and the application has no path to it until Phase 7). The unguarded `advance_stage()` SQL
  helper is dropped. Decided approvals are immutable. **Rejections now work:** the bid returns to
  the gate's prior stage with the reviewer's feedback stored in `bid_feedback`, which the next
  agent run receives and consumes. Re-advancing a gated stage no longer re-runs (and re-bills)
  the agents.
* **W17 auth and abuse protection.** Users + sessions in the database (scrypt hashes; opaque
  random bearer tokens stored only as sha256; 12h TTL; account lockout; generic login failures;
  constant work for unknown users; every attempt audited; one `admin` role per the owner
  decision). `python -m govbid.auth create-admin` (password from prompt/stdin, never argv).
  **Default-closed routing**: every router requires a session unless its module is on a 3-entry
  public list (health, auth, whatsapp); a test walks the OpenAPI schema and asserts 401 for every
  other route, and that the public set equals the reviewed set. The shared `API_KEY` and its
  "open when unset" mode are gone. Approvals take the decider from the session, never the body.
  **Rate limits are enforced** (global, login 5/min, every LLM-starting endpoint, webhook) with a
  spoof-proof client-address rule (`TRUSTED_PROXY_HOPS`). CORS: explicit origins only, wildcards
  rejected at startup, no credentials; docs/OpenAPI off outside development/test; security
  headers.
* **WhatsApp webhook.** Refuses everything (503) until `WHATSAPP_APP_SECRET` is set; verifies
  `X-Hub-Signature-256` over the raw body in constant time before parsing; serves only
  `WHATSAPP_ALLOWED_SENDERS` (empty = nobody); ignores replays; honours the kill switch; replies
  go through the outbound chokepoint; the verify handshake no longer accepts an empty token.
  PDFs from WhatsApp create bids deterministically (no LLM, no base64 in a prompt). The false
  "I'll qualify it automatically" / "auto-approved" replies are gone and the unimplemented
  auto-qualify setting is refused rather than stored. Sender numbers are not sent to the model
  provider and internal error text is not relayed to the chat.

### STATUS_REPORT section 6 after Phase 1

Fixed with named evidence tests (`test_section6_traceability.py`): **#1-16, 20, 21** (1-3, 9,
13-16, 20, 21 were already fixed in Phase 0; Phase 1 adds the stronger DB-level and
artifact-bound coverage for 1, 7, 10). **Deferred, not claimed fixed:** #17 scrapers target
awards (Phase 3); #18 pricing yields $0 / synthetic margin (Phase 6; mitigated: no agent can
write a price); #19 ingestion pastes base64 (Phase 4; mitigated: nothing runs it automatically).

Medium items touched: #23 (false WhatsApp promises) fixed; #26 (truncation reported as success)
fixed; #31 (`/advance` not idempotent) fixed for gated stages (Phase 2 makes the whole engine
durable). #25 (assembly) and the rest remain for Phases 6-7.

### Deferred / not verified

* **[U] Nothing has run against a real LLM.** The tool-use loop, the structured `submit_result`
  flow and the rewritten prompts are exercised only against a scripted fake. Whether a real model
  reliably calls `submit_result`, uses the typed tools well and follows the safety preamble is
  **unproven** until `LLM_MODEL`/`ANTHROPIC_API_KEY` exist. The structural guarantees (nothing a
  model says can approve, advance or reconfigure) do not depend on it; output *quality* does.
* **[U]** GitHub Actions run, Python 3.12, Docker image/compose (unchanged from Phase 0).
* **[R]** The rate limiter is in-memory per process (Phase 10: shared store). Verifying the audit
  chain is O(n) in SQL (fine now; checkpointing is Phase 10). The hash chain *detects* tampering
  by a database owner (who can disable triggers) but cannot *prevent* it; production should run
  the app as a non-owner role and ship the log off-box (Phase 10). Audit inserts serialise on one
  advisory lock; a deadlock between that lock and a row lock would abort one transaction (callers
  retry on the next poll).
* The frontend is still mock data and has no login (Phase 9). The approve API now requires the
  `artifact_hash`, which the UI must show and return.

### Verification run

CI-equivalent sequence, run locally against an **external** PostgreSQL 16.2 + pgvector 0.6.2
(`GOVBID_TEST_DATABASE_URL`, the same path CI uses), every step exit 0 **[V]**:

| Step | Result |
|---|---|
| `ruff check .` | All checks passed |
| `ruff format --check .` | 119 files already formatted |
| `python -m govbid.db.migrate up` (fresh DB) | applied 000-011 + reference seed |
| `python -m govbid.db.migrate up` again | applied 0 migrations (no-op); seed re-run idempotent |
| `python -m govbid.db.migrate status` | all 12 applied, no DRIFT |
| `pytest -q` (one process) | **378 passed, 0 failed, 0 xfailed** (192 s) |

Growth since Phase 0: 222 passed + 4 xfailed -> 378 passed. Not run here: the GitHub Actions run
itself, Python 3.12, the Docker image/compose.

### Owner actions needed for Phase 1 (details in OPEN_QUESTIONS.md)

1. Create the first administrator: `python -m govbid.auth create-admin --email you@...`.
2. Before any agent can run, set budgets (they default to 0 = nothing may spend): `PUT
   /api/controls` with `daily_token_budget` and `per_bid_token_budget` (optionally spend budgets
   plus `LLM_INPUT_USD_PER_MTOK` / `LLM_OUTPUT_USD_PER_MTOK`).
3. Dry-run is ON by default: no WhatsApp reply (or, later, email) leaves the system until you turn
   it off in `/api/controls`.
4. If you want the WhatsApp channel, set `WHATSAPP_APP_SECRET`, `WHATSAPP_VERIFY_TOKEN` and
   `WHATSAPP_ALLOWED_SENDERS`; otherwise the webhook stays refused.
5. Confirm the rejection-routing interpretation and the lockout trade-off (OPEN_QUESTIONS 14, 15).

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

### Strict xfails (executable specs for Phase 1): CLOSED in Phase 1

`test_iteration_ceiling_is_an_error`, `test_truncated_response_is_an_error`, `test_prose_wrapped_compliance_json_must_not_pass` and `test_copilot_has_no_write_tools` were strict xfails. Phase 1 fixed all four; the markers were removed and the tests kept (the copilot test now checks the stronger property that every tool it holds is a read tool). `test_hygiene.py` still requires any future xfail to be strict and to carry a reason.

### Deferred / not verified

* **[U]** GitHub Actions run, Python 3.12, and the Docker image build (Docker daemon not running; `docker-compose.yml` dev stack is written but unexecuted).
* **[U]** CanadaBuys HTML selectors have never been checked against the live site; the scraper tests use synthetic HTML and say so. Phase 3 replaces this with the open-data feed.
* **[U]** No real LLM, OpenAI/Voyage, WhatsApp or SMTP call was made; all external services are replaced by explicit fakes.
* `pgserver` (embedded PostgreSQL) is a dev/test dependency in `requirements-dev.txt`; production images install `requirements.txt` only.

### Owner actions needed (see OPEN_QUESTIONS.md)

Set `LLM_MODEL`; supply the business number and other registrations (leave blank until verified); confirm forward-only migrations; confirm scope identifiers (UNSPSC/GSIN list, value ceiling); say whether the WhatsApp channel should exist at all.
