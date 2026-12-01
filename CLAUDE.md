# CLAUDE.md

Guidance for working in this repository.

## What this is

GovBid prepares Government of Canada (CanadaBuys) bids for one human operator to approve. A FastAPI backend
(`govbid/`) ingests tenders, reads and classifies them, extracts requirements, drafts and prices from a verified
company knowledge base, assembles a package, and stops at human approval gates. A Next.js web app (`frontend/`)
is the operator's interface. The system never signs in to a portal; the only thing it can automate is an email
to the one address a tender names, and only when dry-run and the kill switch are off and a person approved.

**Read first, in this order:** `STATUS_REPORT.md` (the audit of where this started), `PROGRESS.md` (what each phase
built and the evidence), `OPEN_QUESTIONS.md` (decisions and what I assumed), `DEFERRED_TO_DEPLOYMENT.md` (what
the owner must do before going live). `README.md` and older docs are not authoritative where they disagree.

## Rules that outrank everything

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
python -m govbid.db.migrate up        # forward-only, checksummed migrations (000-018)
python -m govbid.orchestrator.worker  # the worker: drives stages, sends, watches deadlines, delivers alerts
python -m govbid.auth create-admin --email you@example.com
```

Layout: `api/` routes (all behind a session except health, login, the signed WhatsApp webhook) · `orchestrator/`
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
```

* **No mock data.** Everything comes from the API through `lib/api.ts`. `lib/types.ts` was written from real
  responses. A failed request is an `ApiError` shown with the server's own words, never an empty state.
* Same-origin: `next.config.mjs` proxies `/api/*` to `API_BASE_URL` (default `http://127.0.0.1:8000`) and sets a
  strict CSP and security headers. The session token is in `sessionStorage` only (OPEN_QUESTIONS 85).
* Single page, hash routes (`#/queue`, `#/bids/<id>/draft`): `lib/router.ts`. Screens are in
  `components/pages/` and `components/bid/`; `components/ui/` is shadcn (generated, not linted).
* `components/approval-card.tsx` is the one decision UI (go/no-go, draft review, final send): it sends the
  artifact hash it displayed and asks for a confirmation before a real send. Change it only with its tests.
* Design: "Precision Monochrome" ink tokens in `app/globals.css`; state is always words, not colour alone.

## Running everything locally (nothing real is reachable)

```bash
python scripts/dev_stack.py [--reset|--no-seed]   # embedded Postgres + migrations + synthetic "[DEMO]" tenders + API on :8000
cd frontend && npm run dev                        # http://localhost:3000  (dev@example.test, password printed by the script)
```

The dev stack refuses to run if `DATABASE_URL` is set and leaves the safe defaults alone (dry-run on, budgets 0).

## Conventions

* Branch per phase (`phase-N-<name>`), small commits, never push or merge to main without being asked. Commit
  messages end with the Co-Authored-By line given by the harness.
* Evidence tags in PROGRESS: **[V]** verified by running it, **[R]** by reading code, **[U]** not verifiable here.
* When a decision is not covered and a wrong guess would be costly: add it to `OPEN_QUESTIONS.md`, pick the most
  conservative option, continue. Owner actions go in `DEFERRED_TO_DEPLOYMENT.md`.
* On this Windows setup, write text that contains backslashes with the editor tools, not shell heredocs.
