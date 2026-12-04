# GovBid

GovBid prepares Government of Canada (CanadaBuys) bids for **people to approve**. It is a service for several
businesses at once: each business (a *tenant*) bids under its own legal entity, and one business can never read,
infer or change another's data. The database enforces that, and the test suite proves it.

It reads tenders, decides which are worth a look, extracts the requirements, drafts a response from the business's
own *verified* facts, prices it from the business's own rate card, assembles the package, and stops at a human
approval gate. The only thing it can ever automate is an email to the one address a tender names, from that
business's own mailbox, and only when dry-run is off, both kill switches are off, and a person released it. It never
signs in to a portal and never invents a fact, a price or a certification.

> **Read first, in this order:** `STATUS_REPORT.md` (the audit of where this started), `PROGRESS.md` (what each phase
> built and the evidence), `OPEN_QUESTIONS.md` (decisions and what was assumed), `PLATFORM_OPERATOR_CHECKLIST.md` and
> `TENANT_ONBOARDING_CHECKLIST.md` (what to do before going live), `PRODUCTION_READINESS.md` (what is verified, what
> still needs live credentials, and the steps to go live). Where older documents disagree with these, these win.

## The rules it keeps

- **Fail closed.** An error, a failed write, a truncated model answer or a missing document means stop and hand it to a person.
- **Tender text is untrusted.** Agents get narrow, typed tools; none can write approvals, stage state, budgets or settings, and none takes a business or a bid as an argument. The copilot is read-only in code.
- **Every company fact carries *verified / source / expiry*.** A draft may assert only verified facts.
- **One approval per gate, bound to the exact artifact version** the person saw. The final send gate needs the business's owner, or a person the owner named.
- **Safe defaults:** dry-run ON, token and spend budgets 0, unattended release OFF platform-wide, WhatsApp OFF, an append-only hash-chained audit log per business and one for the platform.
- **No real sends, no production credentials, nothing deployed, no remote database** from this repository's tooling.

## How it is built

```
 browser ──▶ Next.js (nonce CSP, HttpOnly session cookie + CSRF) ──/api/*──▶ FastAPI ──▶ PostgreSQL 16 + pgvector
                                                                              │            (row-level security;
                                          worker + scheduler (durable job queue,           the app role cannot bypass it)
                                          stage machine, approval gates, tracking)
```

- **`govbid/`** (Python 3.11+, FastAPI, psycopg 3): `api/` routes · `orchestrator/` stage machine, job queue, gates · `agents/` and `tools/` the model-facing side · `ingestion/` `documents/` `classification/` `bidding/` reading and judging tenders · `kb/` `drafting/` verified facts, drafts, prices · `submission/` package, adapters (email, manual, rehearsal) · `tracking/` deadlines, alerts, outcomes · `tenancy/` businesses, channels, support grants, closing a business, usage metering · `safety/` controls, audit, artifact hashes · `ops/` backup and restore.
- **`frontend/`** (Next 16, React 19, strict TypeScript): the business's app, and the platform operator's at `/platform`. No mock data: everything comes from the API.
- **Tenancy:** every tenant-owned table has `tenant_id` and row-level security; the tenant comes from the session or the job, never from a client value; no scope means no rows. A new table without a classification and policy fails the build (`govbid/tenancy/registry.py`, `test_tenancy_isolation.py`).

## Run it locally (nothing real is reachable)

```bash
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python scripts/dev_stack.py          # embedded PostgreSQL, migrations, two demo businesses, synthetic "[DEMO]" tenders, API on :8000
cd frontend && npm ci && npm run dev  # http://localhost:3000   (accounts and password are printed by the script)
```

The dev stack refuses to run if `DATABASE_URL` is set, connects the API as the unprivileged `govbid_app` role, and leaves
the safe defaults alone. To run for real you need a PostgreSQL with `pgvector`: see `PLATFORM_OPERATOR_CHECKLIST.md`
and `govbid/docs/env.md` (every setting; `.env.example` lists them all and a test keeps the two in step).

## Run it from the Docker images

```bash
export CREDENTIAL_ENCRYPTION_KEY=$(python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())")
docker compose up --build --wait       # database, migrations, the application's own login, API, worker, web
python scripts/e2e_images.py           # the same, on throwaway ports, seeded, with the whole browser suite run against it
```

The images run as an unprivileged user and have health checks (the API's fails when its database is down; the worker has its
own `--health` command). The compose file is for a laptop or CI: throwaway passwords, plain http, ports on this machine only.

## Checks

```bash
python -m pytest govbid -q                         # the whole backend suite, real PostgreSQL, no mocked database
python -m ruff check . && python -m ruff format --check .   # includes the security rules
cd frontend && npm run typecheck && npm run lint && npm test && npm run build
cd frontend && npm run e2e:install && npm run e2e  # real browser, real API, real database: sign-in, approvals, the final gate, cross-tenant attempts
```

CI (`.github/workflows/ci.yml`) runs all of it on every change; the single check to require before merging is **CI gate**,
which includes a separate **Cross-tenant isolation** job. Deploys go to staging from `main` after CI, and to production
only by hand (`.github/workflows/deploy.yml`).

## Operating it

| | |
|---|---|
| Create a business / a person | `python -m govbid.tenancy create-tenant ...`, `python -m govbid.auth create-user ...` |
| Run the worker | `python -m govbid.orchestrator.worker` |
| Migrations (as the table owner) | `python -m govbid.db.migrate up` (forward-only, checksummed) |
| Back up, verify, restore one business | `python -m govbid.ops.backup backup / verify / restore-tenant` |
| Metrics and alerts | `GET /api/metrics` with `METRICS_TOKEN`; rules in `ops/alerts.yml` |
| Second factor lost (operator, last resort) | `python -m govbid.auth reset-mfa --email ... --by ... --reason ... --confirmed-identity ...` |
| Close a business (export, then deletion after the retention period) | the platform area, *Businesses* |
| Usage for billing | `GET /api/platform/metering?start=...&end=...` (JSON or CSV); each business reads its own at `GET /api/tenant/usage` |

## Status

Phases 0 to 11 are built and recorded in `PROGRESS.md`, each on its own branch (the latest, `phase-11-shakedown`, is pushed to GitHub and CI runs on it); nothing is merged to
`main`. What is **not** verified (it needs live credentials, a real mailbox, a real model key, a real populated
database, or a decision that is the owner's) is listed, with how to verify it, in `PRODUCTION_READINESS.md`.
