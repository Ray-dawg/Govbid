# CLAUDE.md

Guidance for working in this repository.

## What this is

GovBid prepares Government of Canada (CanadaBuys) bids for the people of each business (a TENANT) to approve. A FastAPI backend
(`govbid/`) ingests tenders, reads and classifies them, extracts requirements, drafts and prices from a verified
company knowledge base, assembles a package, and stops at human approval gates. A Next.js web app (`frontend/`)
is each business's interface (and, at `/platform`, the platform operator's). The system never signs in to a portal;
the only thing it can automate is an email to the one address a tender names, from that business's own mailbox, and
only when dry-run and both kill switches are off and a person approved.

**Read first, in this order:** `STATUS_REPORT.md` (the audit of where this started), `PROGRESS.md` (what each phase
built and the evidence), `OPEN_QUESTIONS.md` (decisions and what I assumed; each is marked PLATFORM, TENANT or
OBSOLETE), `PLATFORM_OPERATOR_CHECKLIST.md` and `TENANT_ONBOARDING_CHECKLIST.md` (what must be done before going
live; they replace the old `DEFERRED_TO_DEPLOYMENT.md`), and `PRODUCTION_READINESS.md` (what is verified and how, what
needs live credentials, the exact steps to go live). `README.md` and older docs are not authoritative where they disagree.

## Rules that outrank everything

* **Tenant isolation is the database's job.** Every tenant-owned table has `tenant_id` and row-level security; the
  app connects as the unprivileged `govbid_app` role and refuses to start as any role RLS does not bind. The tenant is
  set per transaction from the session or the job (`govbid/db/scope.py`: `tenant_scope`, `platform_scope`), never from
  a client value; no scope means no rows. No tool, route or prompt takes a tenant id as an argument. A new table must
  be classified in `govbid/tenancy/registry.py` with a policy or `test_tenancy_isolation.py` fails.
* **A second sign-in factor (TOTP, with recovery codes) is required of every platform staff member, every business owner
  and everyone who holds the release permission** (`govbid/auth/mfa.py`, `totp.py`, `secretbox.py`; migration 021). A password
  alone never makes a session for them: it makes a sealed five-minute challenge, and the session exists only after a code.
  Who must have one follows from who the person is and is checked on **every request** (`principal_for_token`). Losing a
  factor is recoverable only by a recovery code, another owner of the same business, or the operator at the command line
  (`python -m govbid.auth reset-mfa`); **a support grant can do none of it, and no staff route touches anyone's factor**.
  `MFA_ALLOW_UNENROLLED` waives the requirement for development and tests only (refused in production); the browser suite
  and the container stack run without it.
* **Three things only the platform decides, off by default, that no business setting can override** (`platform_controls`):
  unattended release (every bid is released by a person), WhatsApp (email alerts only), and the retention period for a
  closed business. The **final send gate** needs the owner or a person the owner named (`users.can_release`); an approver
  can still reject. Platform staff see no bid content without a support grant the owner gave (72 hours at most, read-only).
* **Nothing outside `db/` may build SQL from outside text or set the business** (`test_no_dynamic_sql.py`: a reviewed list
  of every place SQL text is assembled, a ban on the scope settings elsewhere, and injection payloads through every tool
  and read route). Adding a non-literal SQL call fails that test until it is reviewed and listed.
* Shared tender data (notices, documents, classification, rules-extracted requirements) is written only by platform
  work and read-only to tenants; everything a business adds is its own. Extraction stays a pure function of the tender.

* Fail closed: an error, a failed write, a truncated model answer or a missing document means stop and escalate.
* Tender text is untrusted input. Agents get narrow, typed tools; none can write approvals, stage state, budgets
  or settings. The copilot is read-only in code.
* Every company fact carries verified / source / expiry. Drafts may assert only verified facts. Never invent a
  fact, a price or a certification. Pricing uses the company rate card only.
* One approval per gate, bound to the stage and the exact artifact version.
* Kill switch, global dry-run (ON by default), token and spend budgets (0 by default), append-only audit log.
* Never send a real bid, email or WhatsApp message; never use production credentials; never touch a remote
  database; never deploy or push to main. Do not weaken, skip or delete a test to make it pass; do not mock the
  database in integration tests.

## Backend (`govbid/`, Python 3.11, FastAPI, PostgreSQL 16 + pgvector)

```bash
python -m pytest govbid -q            # whole suite, real PostgreSQL (embedded pgserver locally)
python -m ruff check . && python -m ruff format --check .
python -m govbid.db.migrate up        # forward-only, checksummed migrations (000-021); run as the table owner (DATABASE_MIGRATION_URL)
python -m govbid.orchestrator.worker  # the worker: drives stages, sends, watches deadlines, delivers alerts
python -m govbid.tenancy create-staff --email you@example.com     # platform staff (own accounts, /platform)
python -m govbid.tenancy create-tenant --slug my-business --name "My Business Ltd." --owner-email owner@example.com
python -m govbid.auth create-user --tenant my-business --email you@example.com --role approver
python -m govbid.ops.backup backup --out DIR | verify --backup DIR | restore-tenant --backup DIR --slug S --by YOU   # as the table owner
```

Layout: `tenancy/` tenants, channels, onboarding, support grants, platform auth, closing and deleting a business (`lifecycle.py`), usage metering (`metering.py`) · `ops/` backup, verify, restore one business · `observability.py` request ids, structured logs, metrics (`ops/alerts.yml` has the alert rules) · `db/scope.py` the scope ·
`api/` routes (all behind a session except health, login, the signed WhatsApp webhook; `routes_platform` behind staff) · `orchestrator/`
stage machine, durable job queue, approval gates · `safety/` controls, audit, artifact hashes · `ingestion/`
`documents/` `classification` · `bidding/` hard stops and requirements · `kb/` `drafting/` verified facts, drafts,
prices · `submission/` package, adapters (email, manual, rehearsal) · `tracking/` deadlines, notifications,
outcomes, advisory intelligence · `tests/`.

## Frontend (`frontend/`, Next 16, React 19, TypeScript strict, Tailwind v4)

```bash
cd frontend
npm run dev         # needs the API running (see below)
npm run typecheck   # tsc --noEmit
npm run lint        # eslint (0 errors; warnings are tracked)
npm test            # vitest: unit and component tests (the HTTP boundary is faked)
npm run build       # strict: type errors fail the build
npm run e2e         # real browser (Chromium) against the real API and a production build; `npm run e2e:install` once. E2E_REUSE=1 reuses a running stack
```

* **No mock data.** Everything comes from the API through `lib/api.ts`. `lib/types.ts` was written from real
  responses. A failed request is an `ApiError` shown with the server's own words, never an empty state.
* Same-origin: `next.config.mjs` proxies `/api/*` to `API_BASE_URL` (default `http://127.0.0.1:8000`) and sets the fixed security
  headers; `proxy.ts` builds the Content-Security-Policy fresh for every page request around a one-time nonce
  (`lib/csp.ts`; no inline scripts; every page is rendered per request because of it). The session is an HttpOnly cookie; the page only holds a CSRF token and sends it as
  `X-CSRF-Token` (OPEN_QUESTIONS 85 is resolved). Roles (owner / approver / viewer) hide what a person cannot do; the
  server enforces it. The platform area is `app/platform/` with its own session and `lib/platform-api.ts`.
* Single page, hash routes (`#/queue`, `#/bids/<id>/draft`): `lib/router.ts`. Screens are in
  `components/pages/` and `components/bid/`; `components/ui/` is shadcn (generated, not linted).
* `components/approval-card.tsx` is the one decision UI (go/no-go, draft review, final send): it sends the
  artifact hash it displayed and asks for a confirmation before a real send. Change it only with its tests.
* Design: "Precision Monochrome" ink tokens in `app/globals.css`; state is always words, not colour alone.

## Running everything locally (nothing real is reachable)

```bash
python scripts/dev_stack.py [--reset|--no-seed]   # embedded Postgres + migrations + two demo businesses + synthetic "[DEMO]" tenders + API on :8000
cd frontend && npm run dev                        # http://localhost:3000  (dev@example.test and other@example.test; /platform: staff@example.test; password printed by the script)
```

The dev stack refuses to run if `DATABASE_URL` is set, connects the API as `govbid_app` (migrations as the owner) and leaves the safe defaults alone (dry-run on, budgets 0).

## Conventions

* Branch per phase (`phase-N-<name>`), small commits, never push or merge to main without being asked. Commit
  messages end with the Co-Authored-By line given by the harness.
* Evidence tags in PROGRESS: **[V]** verified by running it, **[R]** by reading code, **[U]** not verifiable here.
* When a decision is not covered and a wrong guess would be costly: add it to `OPEN_QUESTIONS.md`, pick the most
  conservative option, continue, and mark it PLATFORM or TENANT. Operator actions go in
  `PLATFORM_OPERATOR_CHECKLIST.md`; what each business does goes in `TENANT_ONBOARDING_CHECKLIST.md`.
* On this Windows setup, write text that contains backslashes with the editor tools, not shell heredocs.
