# GovBid — Repository Status Report

Audit date: 2026-11-25. Repo state: single commit `717b6e5` ("Initial commit"), branch `main`, clean tree.
Method: read-only. Every code path below was read end to end; existing tests, linter and a set of throw-away probe scripts (kept outside the repo, since deleted) were run. No dependency installs, no migrations, no network calls to external services, no real credentials (the environment contained none).

Evidence tags used throughout:
- **[V]** verified by executing code or tests here
- **[R]** established by reading code only (could not run: needs a live Postgres/Supabase, Anthropic API, or CanadaBuys)
- **[U]** unknown / not verifiable from the repo

---

## 1. Summary

1. **"~60% complete" is not supported by the evidence.** My estimate: **~20% of the product you described** (ingest → classify → bid/no-bid → draft → package → submit) and **~30–35% of the repo's own PRD** (a human-in-the-loop drafting assistant that stops at a Word document). Breadth of scaffolding is high (9 agents, 5 services, 9 SQL migrations, 7-page UI), but **no path has ever been run end to end** against a real database or LLM, and the code contradicts its own schema in at least 8 places.
2. What genuinely works, and only against synthetic input: PDF text/table/chunk service, docx/xlsx assembly service, pricing math, the BaseAgent tool loop, and the shared-API-key middleware.
3. **Gap 1 — the product's defining steps do not exist.** No submission mechanism of any kind (no browser automation, email, upload, or Ariba code; none was ever run), no self-contained vs third-party classification, no document downloader, no OCR, no amendment/closing-date tracking. `READY → SUBMITTED` is a database column flip with no gate (`engine.py:54-58,173-176`) **[V]**.
4. **Gap 2 — nothing is integrated.** Ingestion scrapes historical *awards*, not open tenders, and its primary import path is broken **[V]**; the API queries a `bids` table that no migration creates; HITL inserts violate a CHECK constraint; `agent_logs` inserts use non-existent columns; the frontend is 100% mock data with zero network calls. Tests are green-by-mock: **60 of 159 fail and 5 error when run together exactly as CI runs them [V]**, and CI's lint gate would fail first (72 ruff errors **[V]**).
5. **Gap 3 — safety and security are not production-grade.** Every agent (including the "read-only" copilot) holds unrestricted generic DB write tools, so an agent or prompt-injected tender text can write `approval_queue`/`bid_state` **[R]**; the WhatsApp webhook is exempt from auth and has no signature check **[V]**; API auth is off when `API_KEY` is unset **[V]**; rate limiting is configured but not enforced **[V]**; there is no kill switch, dry-run mode, bid-value cap, spend cap, or working agent audit log.

---

## 2. Stack and architecture

### 2.1 Stack

| Layer | What is in the repo |
|---|---|
| Backend language/framework | Python (Docker/CI pin 3.12; audit machine ran 3.14.3 **[V]**), FastAPI, Pydantic v2 (`requirements.txt`, `Dockerfile:2`) |
| Database | Supabase (Postgres + pgvector, 1536-dim vectors), accessed via `supabase-py` REST client. 9 SQL migrations in `govbid/supabase/migrations/`, 3 seed files |
| Queues | **None.** No Celery/Redis/SQS. "HITL queue" is a DB table (`approval_queue`) polled every 5 s |
| Scheduler | APScheduler `AsyncIOScheduler`, in-process, in-memory jobstore, default job options (`orchestrator/scheduler.py:~95-145`). 4 jobs: ingest every 6 h, award refresh Mon 02:00, benchmark refresh Mon 04:00, approval poll every 5 s |
| LLM provider / model | Anthropic only, **hard-coded** `claude-sonnet-4-20250514`, `max_tokens=4096` (`agents/base.py:31-32`). Not configurable |
| Embeddings | OpenAI `text-embedding-3-small` by default, or Voyage (`services/embed_service.py:27-30`). `.env.example:13` and `config.py:36` say `voyage-3` (1024-dim) — contradicts the 1536-dim column (`004_pgvector_setup.sql:21`) |
| Document processing | PyMuPDF + pdfplumber (PDF only), python-docx, openpyxl |
| Scraping | aiohttp + BeautifulSoup (HTML selectors guessed), PSPC CKAN API (`open.canada.ca`) |
| Messaging | WhatsApp Cloud API webhook (`api/routes_whatsapp.py`) — chat, settings commands, PDF intake |
| Frontend | Next.js 16.2 / React 19.2 / Tailwind 4 / shadcn-Radix, single client page; Vercel Analytics |
| Hosting/deploy | `Dockerfile` (single-process uvicorn), `docker-compose.yml` (dev, `--reload`), GitHub Action `deploy.yml` → Railway. No frontend deploy config, no IaC, no staging |
| CI | `.github/workflows/ci.yml`: ruff → pytest → docker build. Python only |

### 2.2 Data flow — intended vs what is actually reachable

Intended (README/PRD/`engine.py`): scheduler ingests → `rfps` row → `bid_state` row → `/api/bids/{id}/advance` runs the next stage's agent(s) → HITL gate → approval → next stage … → `submitted`.

What actually exists, hop by hop:

1. **Ingestion** — scheduler calls `ingest_awards()` (`scheduler.py:31`), which scrapes *awarded* contracts into the `awards` table (`scraper_service.py:140`, `canadabuys.py:39`). Nothing writes open tenders to `rfps`. The only route to an `rfps` row is the IngestionAgent fed a PDF (WhatsApp upload; the HTTP upload route `/api/bids/ingest` does not exist).
2. **`bid_state` creation** — no code inserts it (only `engine.py:223,245` read/update it). `advance_bid` on a fresh RFP returns "Could not determine current stage" (`engine.py:189-196`) **[R]**.
3. **Stage execution** — each stage needs a manual `POST /api/bids/{id}/advance`. No scheduler job drives bids forward, so there is **no autonomous progression** at all.
4. **Agents** are called with `context={}` (`engine.py:301`); they must fetch everything themselves through generic Supabase tools. The comment "each agent's output feeds context to the next" (`engine.py:314-319`) is not implemented.
5. **Gates** — three exist in `_TRANSITIONS` (`engine.py:28-59`): discovered→qualified, drafting→review, review→ready.
6. **Approval** — human calls `/api/approvals/{id}/approve`; the 5 s poller flips the bid's stage column only (`hitl.py:141-205`). It does **not** run the next stage's agents.
7. **Packaging** — `assemble_proposal` exists but no agent has `ASSEMBLY_TOOLS` (`agents/*.py` import only SUPABASE/EMBED/PDF/PRICING tools) **[V by grep]**. Output is never stored.
8. **Submission** — none. `ready → submitted` is `process_bid` with no agents and no gate.
9. **Post-submission** — `AwardIntelAgent` exists but is not in any transition; unreachable.

### 2.3 Directory layout

| Path | Contents |
|---|---|
| `.github/workflows/` | `ci.yml` (lint/test/docker build), `deploy.yml` (Railway on push to `main`) |
| `data-pipeline/` | Hyphenated dir (not importable as `data_pipeline`): scrapers (CanadaBuys awards, PSPC CKAN), normalizer, embeddings generator, analytics (benchmarks, buyer/vendor profiles), validation scripts, `migrate.sh`, its own tests |
| `frontend/` | Next.js dashboard; all 7 pages + copilot + modal run on static `lib/data.ts` mock data |
| `govbid/` | FastAPI backend package |
| `govbid/agents/` | `BaseAgent` + 9 agents (ingestion, qualification, decomposer, pricing, architecture, writer, compliance, copilot, award_intel) |
| `govbid/api/` | 8 route modules (health, bids, approvals, copilot, activity, analytics, whatsapp; `routes_ingest` is referenced but absent) |
| `govbid/models/` | Pydantic enums and result schemas |
| `govbid/orchestrator/` | State machine (`engine.py`), HITL manager, APScheduler jobs |
| `govbid/prompts/` | 9 system prompts (markdown) — the actual "logic" of most agents |
| `govbid/services/` | pdf, embed, pricing, assembly, scraper, whatsapp, user_preferences |
| `govbid/supabase/` | `migrations/001-009`, `seed/` (company, past performance, templates) |
| `govbid/tests/` | pytest suite (131 tests, heavy `sys.modules` mocking) |
| `govbid/tools/` | Anthropic tool schemas + executors wrapping the services |
| `govbid/docs/` | `env.md` |
| Root | `README.md`, `CLAUDE.md` (stale), `prd.md`/`devplan.md` (+ v3 `.docx`), `Dockerfile`, `docker-compose.yml`, `requirements.txt`, `.env.example` |

---

## 3. Feature status

Status key: WORKING / IMPLEMENTED, UNVERIFIED / PARTIAL / STUB / MISSING (definitions per the brief).

### 3.1 Pipeline stages

| Stage | Status | Key files | Evidence |
|---|---|---|---|
| **Open-tender ingestion from CanadaBuys** (feed/API/scraping, frequency, dedupe, amendments) | **MISSING** | — | No code writes open tenders to `rfps`. Both scrapers filter `status=awarded` (`scraper_service.py:140`, `canadabuys.py:39,132,164`) and write to `awards`. No use of any open-data feed. Frequency of the (award) job: 6 h (`scheduler.py:107`). **No amendment/addendum/closing-date-change handling anywhere** (grep for amend/addend/cancel: only an unrelated `amendment_value` field). `closing_date` is never read by any job (only declared in `models/schemas.py:73`). |
| Award-notice scraping (what exists instead) | **PARTIAL** | `services/scraper_service.py`, `data-pipeline/scrapers/{canadabuys,pspc_scraper}.py`, `normalizers/award_norm.py` | Stops at three points: (a) primary path `from data_pipeline.scrapers...` raises `ModuleNotFoundError` because the dir is `data-pipeline` **[V]** (`scraper_service.py:98`), so the thin fallback runs and emits records with empty `solicitation_number`/vendor/value (`scraper_service.py:~176-190`) that the normalizer is likely to reject **[R]**; (b) DB store `upsert(..., on_conflict="solicitation_number")` (`scraper_service.py:764`) targets a column with only a non-unique index (`002_award_schema.sql:34`) → Postgres rejects it **[R]**; (c) HTML selectors are guesses ("try multiple selectors", `canadabuys.py` `_parse_search_results`) and tests do not use real CanadaBuys HTML **[U vs live site]**. Dedupe: in-batch only (normalizer). |
| Manual PDF ingestion | **PARTIAL** | `agents/ingestion.py`, `prompts/ingestion.md`, `routes_whatsapp.py:_handle_document` | HTTP upload endpoint `/api/bids/ingest` is **MISSING** though `test_api.py`/`test_e2e.py`/PRD expect it **[V: 405]**. Only WhatsApp uploads reach the agent. The whole PDF is pasted into the prompt as base64 text (`ingestion.py:49`) — real tender PDFs will exceed context **[R]**. Prompt tells the agent to store `chunks`, `security_clearance`, `procurement_method` — no such table/columns exist in any migration **[R]**. |
| **Filtering and classification** (self-contained vs third-party) | **MISSING** | — | No code or prompt mentions Ariba, external portals, "third-party", or "self-contained" (grep across repo: zero hits). No uncertainty handling because there is no classifier. |
| Preference-based filtering (keywords/NAICS/value/clearance) | **STUB** | `services/user_preferences.py`, `routes_whatsapp.py` | Preferences are stored in memory and `user_preferences` table (which **no migration creates**); **nothing consumes them** — no ingest/qualify code reads `auto_bid_*`, `min/max_bid_value`, `skip_security_clearance` **[V by grep]**. Frontend "AI Strategy" filters only the mock list client-side. |
| **Document download** | **MISSING** | — | No code fetches tender attachments. `pdf_service` takes bytes only. |
| Document parsing — PDF text/tables/chunking | **WORKING** (synthetic PDFs) | `services/pdf_service.py`, `tools/pdf_tools.py` | 72 service tests pass in isolation **[V]**; `pdf_service.py` 87% line-covered. Tests build PDFs in memory (`conftest.py`), not real CanadaBuys documents **[U]**. |
| Parsing — OCR, scanned PDFs | **MISSING** | — | No OCR library or code path. |
| Parsing — DOCX/XLSX/ZIP/addenda | **MISSING** | — | PDF only. |
| Parsing — French/English | **PARTIAL** | `pdf_service.py:~82-100` | Section-header regexes accept accented capitals and ANNEXE; no language detection, no bilingual-pair handling, no French drafting path. |
| **Requirement extraction** (mandatory, rated, forms, certs, clearance, insurance, deadlines) | **PARTIAL** | `agents/decomposer.py`, `prompts/decomposer.md`, `001_core_schema.sql:47-59` | Entirely prompt-driven; `DecomposerAgent` has no `run` override and no parser/validator — free text goes straight to generic `supabase_insert`. The prompt's output fields (`requirement_id`, `classification`, `source_section`, `points`, `compliance_status="not_started"`) do not match the `requirements` columns (`section_number`, `requirement_type`, `weight`; status must be one of the table's values) **[R]**, so inserts either fail silently or are LLM-improvised. Forms/certs/insurance/clearance/deadline extraction exists only as one sentence in the prompt. Never run against a real LLM **[U]**. |
| **Bid/no-bid decision** | **PARTIAL** | `agents/qualification.py`, `prompts/qualification.md` | LLM scores, JSON regex-parsed (`qualification.py:102-104`); parse failure → `go_decision=False`, approval still requested. "Never Go below 40" is **prompt-only**. Result is not written to `bid_state.go_no_go/qualification_score`. Its approval insert violates the DB CHECK (§6 #2). `auto_qualify_threshold` is unconsumed. |
| **Bid drafting** | **PARTIAL** | `agents/{architecture,writer,pricing}.py`, `prompts/*.md` | Agents exist; data handoff does not (agents get `context={}`, `engine.py:301`, but `WriterAgent._build_input` expects `sections`/`requirements` in context). Sections generated: whatever Architecture decides (prompt describes volumes/sections; no fixed template set). **Company data** comes from LLM queries to `company_profile`/`templates`/past performance via generic tools. **Anti-fabrication is prompt-only** ("Never fabricate…", `[NEEDS INPUT]` flag, `writer.md:37-39`); no code checks for `[NEEDS INPUT]`, verifies claims against the KB, or enforces page budgets **[V by grep]**. Output tokens capped at 4096 per call; truncation (`stop_reason=max_tokens`) is not handled and reported as success (`base.py:146-152`). Never run against a real LLM **[U]**. |
| Pricing logic | **PARTIAL** | `services/pricing_service.py`, `tools/pricing_tools.py` | Math (percentile interpolation, CPI adjust, compare) is tested and passes in isolation **[V]**. But: the benchmark source `price_benchmarks` is built from `award_line_items`, which **no code ever populates** (only reads in `data-pipeline/analytics/benchmarks.py`) → no benchmarks → `unit_price = 0.0` (`pricing_service.py:326`). "Margin" is a fixed assumption (`COST_MULTIPLIER=0.65`, `pricing_service.py:30`), not the company's real cost. No rate card/company cost input exists. |
| **Package assembly** (forms, naming, format/size checks) | **PARTIAL** | `services/assembly_service.py`, `tools/assembly_tools.py` | Builds a cover + TOC field + sections `.docx`, a compliance-matrix `.xlsx`, a pricing `.xlsx` (93% covered; isolated tests pass **[V]**). Gaps: **not wired to any agent**; bytes are returned and never stored; **no tender forms filled** (integrity declaration, etc.); no PDF output; no size/format/page-limit check; includes sections in `review` (not only `final`) status (`assembly_service.py:274`); placeholder `"Company Name"` if profile missing (`:266`); filename not sanitized (`:403`); TOC is an unpopulated Word field (`:171-208`). |
| **Submission** | **MISSING** | `orchestrator/engine.py:54-58` | No mechanism, intended or coded. `process_bid(READY)` returns success with "Advanced bid to submitted" and only updates the column **[V]**. No real or test submission has ever completed (single commit; no code to do so). The `lib/data.ts:327` "Proposal submitted to CanadaBuys" entry is mock text. |
| **HITL queue and approvals** | **PARTIAL** | `orchestrator/hitl.py`, `api/routes_approvals.py` | List/approve/reject endpoints and 5 s poller exist. Breaks: CHECK-constraint violation on insert; duplicate approvals per gate **[V]**; approving both skips a stage **[V]**; rejections ignored; `resolved_by` column mismatch; no UI (§6). |
| **Notifications** | **PARTIAL** | `services/whatsapp_service.py`, `routes_whatsapp.py` | WhatsApp replies to inbound messages only; **no outbound proactive alerts**. `notify_*` preferences unconsumed. Email digest toggle (frontend) is state only. 14% / 0% line coverage on whatsapp route/service **[V]**; never tested against Meta **[U]**. |
| **Deadline tracking** | **MISSING** (backend) / **STUB** (frontend) | `frontend/lib/data.ts:391` | No backend job reads `closing_date`. Frontend `getCriticalBids` runs on mock `daysUntilDeadline`. |
| **Post-submission status tracking** | **MISSING** | `agents/award_intel.py` | Agent exists but is in no transition and nothing calls it. README claims "Submitted → Award Intel". |
| **Company profile / knowledge base** | **PARTIAL** | `003_system_schema.sql:95-114`, `seed/*.sql`, `embeddings/generate.py` | Table + seeds exist: profile for "Myra AI Inc." (with DUNS `123456789`, CAGE `MYRA1` — `company.sql:35` — look like placeholders), 3 named personnel with clearances, 5 past-performance write-ups with specific metrics, 8 `templates` inserts. **No API/UI to edit it**, no provenance/verification, embeddings are not generated on a schedule (only a manual script). Whether the seed facts are real is **[U]** — the Writer is told to treat them as ground truth. |
| **Auth, users, roles** | **STUB** | `main.py:117-144`, `005_rls_policies.sql` | One shared static API key (`X-API-Key`, plain `!=` compare). Works when set **[V: 401 without key]**; **disabled entirely when `API_KEY` is unset** (`main.py:130`) **[V]**. No users, roles, sessions, or per-user identity; `resolved_by` is a free-text string supplied by the caller. RLS policies grant all `authenticated` users full access, but the backend uses the service key (bypasses RLS) and nothing authenticates users. PRD's "Supabase Auth for frontend" is not implemented. |

### 3.2 Backend API surface (11 routes registered **[V]**)

`GET /api/health`, `GET /api/bids`, `GET /api/bids/{id}`, `POST /api/bids/{id}/advance`, `GET /api/approvals`, `POST /api/approvals/{id}/approve|reject`, `POST /api/copilot/chat`, `GET /api/activity`, `GET /api/analytics`, `GET|POST /api/whatsapp/webhook`. PRD lists 11 endpoints; `POST /api/bids/ingest` is the one missing. README lists a different set (`/qualify`, `/decompose`, `/draft`, `/review`, `PATCH`, `DELETE`, `/copilot/history`) — **none exist**.

### 3.3 Frontend pages — all mock

No `fetch`, Supabase client, `NEXT_PUBLIC_*`, auth, or env use anywhere in `frontend/` **[V by grep]**. State is initialised from `bidsData` (`app/page.tsx:115`), 9 hand-written bids dated Jan 2024.

| Page / component | Status | Data source |
|---|---|---|
| Overview (`pages/overview-page.tsx`) | **STUB** | mock `bidsData` aggregates |
| Pipeline Kanban (`pipeline-page.tsx`) | **STUB** | mock; drag-and-drop mutates browser state only (`:58-67`), so a card can be "moved" to Submitted with no backend effect |
| Analytics (`analytics-page.tsx`) | **STUB** | mock aggregates + hard-coded agent list (`:7-15`) |
| Documents (`documents-page.tsx`) | **STUB** | flattened mock document names |
| Contracts (`contracts-page.tsx`) | **STUB** | mock bids filtered to `ready`/`submitted` |
| Activity Log (`activity-log-page.tsx`) | **STUB** | mock activity entries |
| Settings (`settings-page.tsx`) | **STUB** | local React state only; "Human-in-the-Loop", "Auto-Qualification", "Auto-Submit" toggles (`:392-408`) change nothing and nothing reads them |
| Copilot panel (`copilot-panel.tsx`) | **STUB** | keyword string-matching `generateResponse` with an 800 ms fake delay (`:112`, `:333`); the real `/api/copilot/chat` is never called |
| Bid detail modal | **STUB** | mock; "Edit Proposal", "AI Draft Next", "Approve" buttons are `disabled` "Coming soon" (`bid-detail-modal.tsx:141-148`) |
| HITL approval queue page | **MISSING** | — |
| Opportunity list with classification | **MISSING** | — |
| Bid draft viewer/editor | **MISSING** | — |
| Submission status page | **MISSING** | — |
| Login/auth | **MISSING** | — |

---

## 4. Autonomy and safety controls

**What exists**

- Three approval gates in the state machine: `discovered→qualified`, `drafting→review`, `review→ready` (`engine.py:28-59`). Each is *attempted*; because of the CHECK-constraint mismatch (§6 #2) the insert fails against the schema as written **[R]**.
- Two DB audit triggers (stage changes, approval decisions → `agent_logs`) in `008_triggers.sql` — **but `migrate.sh` never applies 007–009** (`migrate.sh:29-36`), so they exist only if migrations are applied some other way.
- Agent loop limits: max 10 tool iterations, 3 API retries (`base.py:33-35`).
- Prompt-level rules only: "Qualification must be pending_approval", "No-Go below 40", "never fabricate", "copilot is read-only".
- A shared API key (when configured).

**What does not exist** (stated plainly)

- **No approval gate before submission** (PRD says three gates including "Final Submission", `prd.md:948`; the engine has none for `ready→submitted`, and the DB CHECK allows a `submission` checkpoint that nothing uses).
- **No submission code**, therefore nothing can wrongly submit — but also the stage flag can be flipped to `submitted` by one authenticated (or, in dev mode, unauthenticated) `POST /advance` **[V]**.
- **No kill switch, no dry-run/simulation mode, no global pause.** The frontend toggles are cosmetic.
- **No bid-value limit, spend limit, token budget, or per-day/per-bid cap.** `min/max_bid_value` preferences are unconsumed.
- **No working audit log of agent actions.** `BaseAgent._log_run` inserts columns that do not exist (`tokens_used`, `duration_seconds`, `iterations`, `output_preview`) and omits the NOT NULL `action`; status values `success/error` violate the CHECK. The insert returns an error dict, which is swallowed with no warning **[R]** (`base.py:274-289` vs `003_system_schema.sql:10-24`). Individual tool calls are not logged anywhere (the `tool_calls` column is never written).
- **No separation of agent privileges.** Every agent gets `SUPABASE_TOOLS` including `update`, `upsert`, and arbitrary `rpc` on any table (`supabase_tools.py:440-446`), including `approval_queue` and `bid_state`. Tender text is untrusted input; a prompt-injected or confused agent can mark an approval `approved` and the poller will advance the bid **[R]**. The copilot prompt says "read-only" (`copilot.md:33`) but `CopilotAgent` receives the same write tools (`copilot.py:32`).
- **No idempotency guard.** Repeated `/advance` calls re-run (and re-bill) agents and enqueue additional approvals.
- **Fail-open parsing.** `ComplianceAgent` treats unparseable output as `passed=True` with zero findings and requests no approval **[V]** (§6 #6).
- **No second-person review/four-eyes, no per-user identity** on approvals.

---

## 5. Quality and production readiness

**Tests** (159 total: 131 backend + 28 data-pipeline). Environment: Python 3.14.3, mocks only, no credentials.

| Run | Result |
|---|---|
| CI-equivalent `pytest` from repo root (with the CI env vars) **[V]** | **60 failed, 94 passed, 5 errors** |
| Each backend file in isolation **[V]** | `test_agents` 16/16, `test_orchestrator` 20/20, `test_services` 72/72 pass; `test_api` 9 pass / 9 fail; `test_e2e` 5 errors |
| `data-pipeline/tests` **[V]** | 26 pass, 2 fail |

Why they fail: (a) cross-file pollution — `test_agents.py` and `test_api.py` replace modules in `sys.modules` with `MagicMock`s, and `conftest._restore_mocked_modules` (`conftest.py:35`) deletes them at each test, so results depend on collection order; (b) `test_api`/`test_e2e` require the non-existent `/api/bids/ingest` (405); (c) `TestHealth::test_health_degraded` fails because the real endpoint reports `supabase_connected: true` with no Supabase configured — a **real defect** the mock hides; (d) 2 real data-pipeline bugs: `$1,234,567.89 CAD` parses to `0.0` / the record is rejected as "missing award_value" (`pspc_scraper.py:63-70`, `award_norm.py`).

What is and is not tested:
- Tested (mocked): BaseAgent loop, orchestrator transition table, HITL manager against mocked DB, PDF/pricing/assembly/embedding services with synthetic data.
- **Not tested at all:** anything against real Postgres (which is how the schema/code mismatches in §6 survived), real LLM output parsing, real CanadaBuys HTML, the WhatsApp route/service (14%/0%), `user_preferences` (0%), scheduler jobs, auth middleware ordering. The "e2e" tests exercise a missing route, an enum, and mocks — **no test runs a pipeline**; `TestCanadaBuysScraper` tests only import the function and `assert callable(...)` (`test_pipeline.py:286`).
- Line coverage with isolated runs merged, test files excluded: **63%** (`govbid/`), meaningless for DB/LLM paths because they are mocked **[V]**.

**Lint / type / build**
- `ruff check .`: **72 errors** (39 unused imports, 22 E402, 9 unused variables, 1 undefined name, 1 redefinition); `ruff format --check`: **37 of 68 files would be reformatted** **[V]**. CI's `lint` job gates `test` and `build` (`ci.yml:33`), so CI would stop at lint.
- No Python type checker configured.
- Frontend `eslint`/`tsc`/`next build`: **not run** — `node_modules` absent and installing was out of scope. `npm run lint` calls `eslint .` but `eslint` is not a dependency and no config exists, so it cannot succeed as written **[R]**. `next.config.mjs:4` sets `ignoreBuildErrors: true`, so TypeScript errors cannot fail a build. Frontend has no CI job.

**Error handling and retries**
- LLM calls: 3 retries, exponential backoff on 429/5xx/connection errors (`base.py:322-365`). Reasonable; no budget, no circuit breaker.
- **DB errors are swallowed into `{"error": ...}` dicts** (`supabase_tools.py:183-185`) and most callers never check them: approve/reject report success (`routes_approvals.py:50-55`), health reports healthy, `_log_run` loses logs, stage updates may silently no-op.
- Truncated/aborted agent loops are reported as `success` (`base.py:146-152`).
- `/api/copilot/chat` returns raw exception text to clients (`routes_copilot.py:34`).

**Logging/monitoring** — stdlib logging with a JSON-ish format string that produces invalid JSON when messages contain quotes (`main.py:31-33`); request timing middleware; no request IDs, metrics, tracing, alerting, or Sentry. `/api/health` cannot detect a DB outage **[V]**.

**Secrets handling** — **No committed secrets found** (pattern scan for Anthropic/OpenAI/AWS/GitHub/Slack/JWT/private-key formats and a git-history check: none). Only `.env.example` is tracked; values are placeholders. Risks: no `.dockerignore` and `COPY . .` (`Dockerfile:12`) mean a developer's local `.env` would be baked into the image; `.env.example:20` ships `API_KEY=your-api-key-here`. `.env.example` omits variables the code needs: `OPENAI_API_KEY`, `VOYAGE_API_KEY`, `EMBEDDING_PROVIDER`, `COST_MULTIPLIER`.

**Config** — three inconsistent mechanisms: pydantic `Settings` (loads `.env`), `os.environ` in `tools/supabase_tools.py:33` and `agents/base.py:89`, `os.getenv` in services. With only a `.env` file, Supabase tools fail ("SUPABASE_URL … must be set") while `Settings` is populated **[V]**. Works only if variables are exported (Docker `--env-file`).

**Database migrations** — 9 hand-written SQL files; runner `data-pipeline/migrate.sh` applies **only 001–006** (`:29-36`), has no rollback SQL in any migration **[V]**, re-runs seeds on every `--up` (not idempotent; `company_profile` has no unique key), and expects a Postgres URI in `SUPABASE_URL` (`:15`) whereas the app uses that variable as the REST URL. `009_realtime_config.sql:19-20` uses `ALTER PUBLICATION … DROP TABLE IF EXISTS`, which I believe is not valid PostgreSQL syntax **[U — no Postgres available]**.

**CI/CD** — `ci.yml` Python only. `deploy.yml` runs on every push to `main` independently of CI (no `needs`, no environment protection), runs `railway up` with no migration step or smoke test. Image runs as root, no HEALTHCHECK, single uvicorn worker.

**Rate limiting** — `slowapi` `Limiter(default_limits=["60/minute"])` is created (`main.py:108`) but neither `SlowAPIMiddleware` nor any `@limiter.limit` is applied: **90 requests in a loop all returned 200 [V]**. Expensive LLM endpoints (`/copilot/chat`, `/advance`, WhatsApp) are unthrottled.

**Background jobs** — in-process APScheduler with in-memory store: jobs are lost across restarts, run once per uvicorn worker (duplicate polling/ingest if scaled), no misfire/coalesce/max-instances settings, no locking. The approval poller marks `decided_at` *before* advancing the stage (`hitl.py:150-157` then `:204`), so a failed advance consumes the approval permanently **[R]**.

---

## 6. Bugs and risks (most severe first)

**Critical**

1. **Stage can reach `submitted` with no submission and no gate.** `engine.py:54-58` (READY→SUBMITTED, no agents, `requires_hitl=False`) then `:173-176`. `process_bid(READY)` → `success`, "Advanced bid to submitted" **[V]**. Contradicts PRD's final-submission gate (`prd.md:948`).
2. **HITL cannot work against the schema as written.** Code writes `checkpoint_type` values `qualification_go_nogo`, `compliance_review`, `discovered_to_qualified`, `drafting_to_review`, `review_to_ready` (`hitl.py:50`, `engine.py:161`, `qualification.py:75`, `compliance.py:95`); the table only allows `qualification|compliance|submission` (`003_system_schema.sql:41-42`). Every approval insert fails → `RuntimeError` (`hitl.py:~64`) → `/advance` 500s at gated stages; `QualificationAgent` swallows it (`qualification.py:85-88`) and proceeds with no approval **[R]**.
3. **Backend queries a table that does not exist.** `bids` is used at `routes_bids.py:36,52,85`, `routes_health.py:27`, `routes_analytics.py:21`, `data-pipeline/analytics/vendor_intel.py:93`; migrations define `rfps` + `bid_state` only. Against a real DB: `GET /bids` → empty, `GET /bids/{id}` → 404, `/advance` → 404 always **[R]**. Mock-based tests hide this.
4. **Unauthenticated, unsigned WhatsApp webhook.** Exempt from API key (`main.py:117`); handler (`routes_whatsapp.py:52`) never verifies Meta's `X-Hub-Signature-256` or a sender allowlist. Anyone who can reach it can trigger LLM spend, ingestion runs, and DB-writing copilot calls. POST with no key/signature → 200 **[V]**.
5. **Agents can write anywhere, including their own approvals.** `supabase_update/upsert/rpc` on any table for every agent (`supabase_tools.py:440-446`; copilot at `copilot.py:32` despite `copilot.md:33`). Untrusted tender text + write access to `approval_queue`/`bid_state` = self-approval path **[R]**.
6. **Compliance check fails open.** Output must be pure JSON (`compliance.py:53`); typical prose-wrapped JSON → `JSONDecodeError` → `passed=True`, 0 findings, **no approval requested** (`:56,60,67`) **[V]**. If the model follows its own prompt schema (`compliance.md`: `findings[{id,severity,…}]`, no `status`), `ComplianceFinding(**f)` raises an uncaught `ValidationError` (`schemas.py:36-40`) and the run errors **[V]**. Prompt schema and parser disagree on field names throughout (`overall_status` vs `passed`, `mandatory_compliance` vs `mandatory_met/total`).
7. **Duplicate approvals; approving both skips a stage.** `QualificationAgent` enqueues `qualification_go_nogo` itself (`qualification.py:71-84`) and the orchestrator enqueues `discovered_to_qualified` again (`engine.py:154-171`) **[V: 2 rows]**. `resume_after_approval` advances the stage column once per approval regardless of checkpoint (`hitl.py:202-204`); approving both moved `discovered → qualified → decomposition` with no agent run **[V]**. Same pattern at the compliance gate.

**High**

8. **Rejections are ignored.** Only `approved` rows are polled (`hitl.py:~120-130`); a rejected gate leaves the bid stuck with no retry/feedback path **[R]**. Approve/reject do not check current status; a decided item can be flipped.
9. **Approve/reject silently fail when `resolved_by` is sent.** Code writes column `resolved_by` (`routes_approvals.py:47-48,72-73`); table column is `decided_by` (`003:48`). The update error dict is never checked (`:50-55`), so the API returns `{"status":"approved"}` while nothing changed **[R]**.
10. **Agent audit log is non-functional** (`base.py:274-289` vs `003:10-24`; see §4). Analytics reads `tokens_used` (`routes_analytics.py:34`), a column that doesn't exist **[R]**.
11. **API auth bypass by default.** `API_KEY` unset → all endpoints open (`main.py:130`) **[V]**; `API_KEY` is `Optional` (`config.py:51`) and docs mark it "Required" (`docs/env.md`). Key compared with `!=` (not constant-time).
12. **Rate limiting not enforced** (`main.py:108`) **[V]**.
13. **Health check cannot fail.** `routes_health.py:26-30` wraps a call that never raises (`supabase_tools.py:183-185` returns an error dict) → always "healthy" **[V]**.
14. **Awards store fails.** `upsert(on_conflict="solicitation_number")` (`scraper_service.py:764`) with only a non-unique index (`002:34`); multiple awards can legitimately share a solicitation number **[R]**.
15. **Scraper primary path unimportable** (`data_pipeline` vs `data-pipeline`): `scraper_service.py:98` and four other imports **[V]**; the real scraper/normalizer never run in production, only the thin fallback.
16. **Migrations incomplete.** `migrate.sh:29-36` omits 007 (similarity RPCs `match_*`, `advance_stage`), 008 (audit triggers), 009 (realtime). Without 007, `embed_search` (carried by all 9 agents via `EMBED_TOOLS`) has no RPC to call and fails **[R]**.
17. **Wrong scrape target.** Both CanadaBuys scrapers target `status=awarded` pages; the product needs open tenders (`scraper_service.py:140`, `canadabuys.py:39`).
18. **Pricing produces $0 line items** when no benchmarks exist (`pricing_service.py:326`), and `award_line_items` is never populated; margin shown is a constant (`:30`) **[R]**.
19. **Ingestion agent embeds whole PDF as base64 in the prompt** (`ingestion.py:49`) — fails/costs heavily on realistic tender PDFs **[R/U]**; no `chunks`/document table exists for the output the prompt demands.
20. **Embedding configuration contradictions.** `.env.example:13`/`config.py:36` `voyage-3` (1024-dim) vs `embed_service.py:27-30` default OpenAI 1536 vs `vector(1536)` (`004:21`); Voyage path falls back to `ANTHROPIC_API_KEY` as a Voyage key (`embed_service.py:214`).
21. **`.env`-only configuration breaks tools/agents** (`supabase_tools.py:33`, `base.py:89`) **[V]**.

**Medium**

22. **Cross-user preference leak.** `get_preferences` returns a shallow copy of module defaults (`user_preferences.py:52-53`); `routes_whatsapp.py:189` appends to the shared list. After user A adds keyword "cloud", user B's defaults contain "cloud" **[V]**. `load_preferences_from_db` is never called, so persisted prefs are never reloaded; `user_preferences` table has no migration.
23. **False user-facing promises.** WhatsApp says "I'll qualify it automatically" (`routes_whatsapp.py:277`) and "Bids scoring ≥N will be auto-approved" (`:204`); no code does either.
24. **Analytics undercounts**: `execute_supabase_query` defaults `limit=50` (`supabase_tools.py:169`), so `routes_analytics.py:21-22` totals cap at 50 **[R]**.
25. **Assembly can ship unfinished drafts**: includes `review` sections (`assembly_service.py:274`), no `[NEEDS INPUT]` gate, placeholder company name (`:266`), unsanitized filename (`:403`), unpopulated TOC.
26. **Truncation/loop-limit reported as success** (`base.py:146-152`); fixed 4096 output tokens (`:32`); model hard-coded to a dated Sonnet-4 snapshot (`:31`) — confirm its retirement date **[U]**.
27. **Data-pipeline currency bug** (`pspc_scraper.py:63-70`, `award_norm.py`) drops "CAD"-suffixed values **[V]**.
28. **Seed data risk.** `company.sql` contains specific personnel, clearances, certifications ("Indigenous Business"), DUNS/CAGE placeholders, and quantified past-performance claims (`past_performance.sql`). If any are fictional, drafted bids will assert them as fact. `migrate.sh` seeds them into whatever DB it targets, repeatedly.
29. **Route registration hides failures**: `main.py:198` lists `routes_ingest` (absent); `ImportError` is swallowed at DEBUG level (`:222-223`), so the app starts without it.
30. **Frontend**: `ignoreBuildErrors: true` (`next.config.mjs:4`); lint script has no eslint dependency; drag-to-"Submitted" and the Auto-Submit toggle (`settings-page.tsx:404-408`) mislead operators; copilot footer says "All outputs require human approval before submission" (`copilot-panel.tsx:590`) while no such enforcement exists.
31. **Operational**: scheduler duplicates per worker; approvals consumed before advance (`hitl.py:150-157`); `/advance` not idempotent; image has no `.dockerignore`, runs as root; deploy ungated by CI.
32. **CORS** allows no `PATCH` (`main.py:94`) though README documents it; `docs/env.md` says CORS defaults to `*` but `config.py:42` defaults to `https://app.govbid.ai`.

**Documentation contradictions to be aware of**
- `CLAUDE.md` says the backend/API/DB are "planned" and "not wired up"; the repo contains a full FastAPI backend (9 agents, 8 route modules, 7 services, 9 migrations). Its frontend description is accurate. It is stale and will mislead tooling.
- `README.md` documents endpoints that don't exist, a `shared/` dir and `frontend/README` that don't exist, and says `govbid/supabase/` is a "database client".
- PRD says three HITL gates incl. final submission and "assemble submission-ready documents" (human submits); your brief describes autonomous end-to-end submission. These are different products (see §7).

---

## 7. Open questions for the owner

1. **Submission mechanism.** How is a CanadaBuys bid actually submitted for the tenders you target (supplier-account upload on CanadaBuys itself, email/epost-style delivery to a bid-receiving address, SAP Ariba or another external portal, paper)? This varies by tender and I have not verified which methods exist for which tenders — please confirm. Is unattended submission acceptable at all, given the PRD mandates a human "Final Submission" gate?
2. **Which legal entity bids?** Seeds assume "Myra AI Inc." Is that the entity? Are DUNS `123456789`, CAGE `MYRA1`, the three named personnel, their clearances, the "Indigenous Business"/"Small Business" certifications, and the five past-performance write-ups real and verifiable? Do you hold the registrations/accounts (e.g., supplier/business-number registration) needed to submit?
3. **Tender categories in scope.** Goods / services / construction? NAICS/GSIN/UNSPSC set? Value ceiling? Which procurement vehicles (competitive RFP, ACAN, standing offers, supply arrangements, ProServices/TSPS, set-asides)? Security-clearance-gated tenders: excluded or handled?
4. **Definition of "self-contained."** Exactly which CanadaBuys fields/pages make a tender self-contained vs third-party? What should happen on uncertainty (default to human queue?).
5. **Data source and terms.** Open-data feed vs scraping HTML; have you reviewed CanadaBuys terms for automated access and bid-document download (including authenticated downloads)?
6. **Language.** Must drafts be bilingual or French-only for some tenders?
7. **Autonomy policy.** Bid-value caps, who can approve what, liability for a wrong bid, retention of audit records, dry-run requirement before first live submission.
8. **LLM and residency.** PRD states Canadian data residency; Anthropic/OpenAI calls leave Canada unless arranged. Is that acceptable for tender documents?
9. **Has any of this ever run?** Is there a provisioned Supabase project with the migrations applied (and how, given `migrate.sh` skips 007–009)? Has an LLM run ever produced stored output? Nothing in the repo shows it.
10. **What does "60%" measure** — files/components present, or working capability? Under the former it may hold; under the latter see §1.
11. **Users.** Who are the users and roles (single operator via WhatsApp, a team on the web)?

---

## 8. Remaining work

Sizes: **S** ≈ under 1 day, **M** ≈ 2–5 days, **L** ≈ 1–3+ weeks (single engineer, rough). "Dep" lists prerequisite IDs. Nothing here has been started.

| ID | Item | Size | Dep |
|---|---|---|---|
| W1 | Owner decisions in §7 (submission method, entity, scope, autonomy policy, self-contained definition) | S | — |
| W2 | Stand up a real Postgres/Supabase test environment; apply all migrations 001–009; fix/verify `009` syntax | M | — |
| W3 | Reconcile code with schema: `bids` vs `rfps`/`bid_state`, `approval_queue.checkpoint_type` values, `agent_logs` columns, `decided_by`, unique key for awards upsert, document/chunk storage table, `user_preferences` table, create `bid_state` on ingest | L | W2 |
| W4 | Replace generic `supabase_*` agent tools with narrow, typed, per-agent tools; make copilot truly read-only; deny agent writes to `approval_queue`/`bid_state` | M | W3 |
| W5 | Open-tender ingestion (verified feed or scraper) → `rfps`, dedupe, amendment and closing-date-change tracking, cancellation handling | L | W3 |
| W6 | Self-contained vs third-party classifier (rules first, LLM second), uncertainty → human queue, stored rationale | M | W1, W5 |
| W7 | Tender document downloader (attachments, addenda), DOCX/XLSX/ZIP parsing, OCR, bilingual handling; store originals in object storage | L | W5 |
| W8 | Requirement extraction with enforced structured output (tool-use JSON schema), validation, mapping to `requirements`; forms/certs/insurance/clearance/deadline extraction | L | W3, W7 |
| W9 | Bid/no-bid: deterministic hard stops (clearance, set-aside eligibility, value, deadline, missing mandatory capability) before LLM scoring; persist to `bid_state` | M | W8, W11 |
| W10 | Company knowledge base: verified profile, past performance, personnel, certifications; admin API/UI; provenance and expiry | M | W1 |
| W11 | Drafting: structured outputs, claims restricted to KB facts with citations, automated claim/`[NEEDS INPUT]` checks, page-limit enforcement, French support if required | L | W8, W10 |
| W12 | Pricing: real rate card/cost inputs, populate `award_line_items` or drop benchmark dependency, remove synthetic margin, human price approval | L | W10 |
| W13 | Package assembly: wire to orchestrator, tender-specific forms, PDF output, naming/size/format checks, storage with versions, only `final` sections | L | W11, W12 |
| W14 | **Submission mechanism** (per W1) incl. test/sandbox submission harness and receipts; third-party handoff package for the human queue | L | W1, W13 |
| W15 | Orchestrator rebuild: durable job queue, idempotent steps, automatic stage driving, per-stage retries, single approval per gate bound to stage+artifact version, handle rejections, locking across workers | L | W3 |
| W16 | Safety controls: final-submission gate enforced in DB, kill switch, dry-run mode, bid-value/spend/token budgets, complete audit log of every tool call and decision | M | W15 |
| W17 | Auth: Supabase Auth or equivalent, users/roles, no default-open API, per-user approval identity, WhatsApp signature verification + sender allowlist, enforce rate limits (`SlowAPIMiddleware`), tighten CORS | M | W3 |
| W18 | Deadline tracking, outbound notifications (email/WhatsApp), post-submission status tracking, wire `AwardIntelAgent` | M | W5, W14 |
| W19 | Frontend: replace mock data with API/Realtime; build opportunities (with classification), HITL queue, draft viewer/editor, submission status, login | L | W3, W17 |
| W20 | Test suite: remove `sys.modules` mocking, Postgres-backed integration tests, recorded-LLM-output parsing tests, e2e on fixture tenders, fix 2 data-pipeline failures, real CanadaBuys HTML fixtures | M | W2 |
| W21 | CI/CD: ruff clean (S), frontend lint/typecheck/build jobs, drop `ignoreBuildErrors`, gate deploy on CI, migration step, `.dockerignore`, non-root image, healthcheck, staging | M | W20 |
| W22 | Migration tooling: apply all migrations, rollback scripts, idempotent seeds, DB URL vs REST URL separation | S | W2 |
| W23 | Config consolidation: single settings source, document every env var, consistent embedding provider/dimension, configurable model ID | S | — |
| W24 | Observability: valid JSON logging, request IDs, metrics/alerting, health check that actually checks DB/LLM | M | W3 |
| W25 | Legal/compliance review (site terms, automated access, data residency, accuracy of bid representations) | M | W1 |
| W26 | Refresh `CLAUDE.md`/`README.md` to match reality | S | — |

---

## Appendix A — Commands run and results

| Check | Result |
|---|---|
| `pytest govbid/tests` (alphabetical, one process) | 50 failed, 76 passed, 5 errors |
| `pytest` from repo root with CI env vars | **60 failed, 94 passed, 5 errors** |
| Each backend test file alone | agents 16/16, orchestrator 20/20, services 72/72, api 9 pass/9 fail, e2e 5 errors |
| `pytest data-pipeline/tests` | 26 pass, 2 fail (currency parsing) |
| Merged isolated coverage (tests excluded) | 63% of `govbid/` lines |
| `python -m ruff check .` | 72 errors |
| `python -m ruff format --check .` | 37 files would be reformatted, 31 already formatted |
| Frontend `eslint`/`tsc`/`next build` | Not run (no `node_modules`; installing out of scope) |
| Secret scan (pattern + git history) | none found |
| Probe scripts (real app, real slowapi, patched DB/LLM, no network) | 90/90 requests 200; health "healthy" with no Supabase; webhook accepted without key/signature; compliance fail-open + ValidationError reproduced; `READY→submitted` reproduced; duplicate approvals (2) and stage skip reproduced; `.env`-only config failure reproduced; shared-default preference leak reproduced |
| Not possible here | Anything needing live Postgres/Supabase, Anthropic/OpenAI/Voyage APIs, CanadaBuys, Meta WhatsApp, Railway/Vercel |

Cleanup: the repo was verified pristine (`git status --porcelain --ignored` empty) after the audit apart from this file.

## Appendix B — What is genuinely solid

- Clear stage model and transition table; enums consistent between backend and frontend types.
- `BaseAgent` loop with retry/backoff and tool dispatch is clean and tested.
- `pdf_service`, `pricing_service` math, and `assembly_service` are real, tested implementations (isolated, synthetic inputs).
- Migrations 001–006 are coherent SQL; RLS enabled on all tables; no secrets committed.
- The prompts are thoughtful and domain-aware (Canadian procurement vocabulary, evaluation structure); they are the most valuable asset here, but their output contracts must be reconciled with the schema and parsers.
