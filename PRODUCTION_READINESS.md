# PRODUCTION READINESS

Where GovBid stands before it holds a real business's data: **what is verified and how, what needs live
credentials or real systems, and the exact steps to go live**, split into platform steps and per-business steps.

**The short version.** The code is feature-complete for the brief, and every claim below marked **[V]** was
checked by running something that would have failed if the claim were false. Nothing here has touched a real
mailbox, model, WhatsApp account, remote database, GitHub run or container registry, so a list of things only you
can verify (Part 3) stands between this and a first real bid. None of them is a code change; each is a setting,
a credential, a decision or a check on a real system.

Evidence tags (as in `PROGRESS.md`): **[V]** verified by running it, **[R]** verified by reading the code,
**[U]** cannot be verified from here. The exact numbers of the last uninterrupted run (backend tests, frontend
tests, browser tests, lint, typecheck, build) are in `PROGRESS.md`, "Phase 10". Decisions are in
`OPEN_QUESTIONS.md` (numbers like Q95); the operator and business to-do lists are `PLATFORM_OPERATOR_CHECKLIST.md`
and `TENANT_ONBOARDING_CHECKLIST.md`.

---

## Part 1. What is verified, and how

### Isolation: one business cannot read, infer or change another's

| Claim | Evidence | |
|---|---|---|
| Every table is classified, and a tenant table without row-level security fails the build | `test_tenancy_isolation.py`: the catalogue check, shown to catch an unclassified and an unprotected table | **[V]** |
| For every tenant-owned table, business B cannot read, list, count, change, delete or write a row as business A (rows planted by the table owner, B acts through the real application role) | `test_tenancy_isolation.py`, one case per table | **[V]** |
| The application's database role cannot bypass row-level security and refuses to start as one that can | `test_tenancy_isolation.py` (role attributes), start-up check in `govbid/db/__init__.py` | **[V]** |
| Agents, tools, vector search and the copilot are bound to one business; an obedient model told (by a tender, or by a business's own upload) to read another business gets nothing | `test_tenancy_agents.py` (a fake model that obeys every instruction) | **[V]** |
| Files, the shared pipeline, jobs, alerts, the overlap rule and a two-business concurrent dry-run keep everything apart | `test_tenancy_files.py`, `test_tenancy_pipeline.py` | **[V]** |
| Every route answers 401 without a session, and no route takes a business as an argument | `test_tenancy_routes.py` (a sweep of every route) | **[V]** |
| Another business's ids cannot be read, guessed or changed from a signed-in browser or a token, and a foreign id looks exactly like one that does not exist | `frontend/e2e/03-cross-tenant.spec.ts` (real browser, real API, real database) | **[V]** |
| No outside text becomes SQL | `test_no_dynamic_sql.py`: every place SQL text is assembled is on a reviewed list (a new one fails the build); nothing outside `db/` sets the business or the role; no tool or route is a generic query; injection payloads through **every field of every agent tool** and **every query/path value of every read route** leave the schema, businesses, audit trail, role and policies intact and another business invisible; mutation-tested (a tool that interpolates its input is caught) | **[V]** |
| The same, read by a person | An independent reviewer read all 72 non-literal SQL call sites (64 functions) and found every value bound and every identifier from a constant or fixed allowlist | **[R]** |
| Migration 019 keeps everything derived from a private document private, and does not strand a shared tender | `test_tenancy_migration.py` (a hand-built legacy database; fails against the earlier migrations) | **[V]** |

### Safety rules still hold

| Claim | Evidence | |
|---|---|---|
| Dry-run ON, budgets 0, no channels, empty knowledge base, autodrive off for a business made by the platform (no test helper granting anything) | `test_tenancy_api.py::test_a_business_made_by_the_platform_has_every_safe_default_and_nothing_else` | **[V]** |
| **Unattended release is off platform-wide**, no business setting can turn it on, the plan and the database both refuse, and a held bid says the same words whether or not another business bids on the tender | `test_tenancy_policy.py` (Q95) | **[V]** |
| **The final send gate needs the owner or a named person**; no approver starts with it; taking it away works inside a signed-in session; every other path to that approval was searched | `test_tenancy_policy.py`; `frontend/e2e/04-roles-and-release.spec.ts`; the independent review of the paths that can decide an approval | **[V]** / **[R]** |
| A bid is sent only from the mailbox of the business whose legal name is on the package; a different entity, an empty name on either side, or another business's authorisation sends nothing (6 tests; 4 fail when the checks are removed) | `test_submission_adapters.py` | **[V]** |
| A mailbox password is encrypted at rest, never returned, useless in another business's row, and cannot point at the platform's own network | `test_tenancy_api.py` | **[V]** |
| Suspend, the business's kill switch and the platform's kill switch stop in-flight jobs; a closed business is halted the same way | `test_tenancy_pipeline.py`, `test_tenancy_lifecycle.py` | **[V]** |
| WhatsApp is off for every business: nothing is registered, routed or sent while the platform has it off | `test_tenancy_policy.py` (Q98) | **[V]** |
| Support access is owner-granted, read-only, at most 72 hours (also a database constraint), revocable, logged to both audit trails, and gives nothing for a suspended or closed business | `test_tenancy_policy.py`, `test_tenancy_api.py`, `test_tenancy_lifecycle.py`, `e2e/05-platform.spec.ts` (Q106) | **[V]** |
| Two people (or a person and a drafting job) cannot overwrite each other's draft section: a stale save is refused and changes nothing; six saves at once, exactly one wins; an agent run will not overwrite what someone changed after it began | `test_draft_versions.py`, `frontend/tests/draft-versions.test.tsx` | **[V]** |

### Closing a business, deleting its data, backup and restore

| Claim | Evidence | |
|---|---|---|
| A business can be closed, reinstated until its date, and deleted for good after a platform-set retention period (30 days default, fixed per business when it closes); the database function refuses early, twice, to an open business, and to a caller who is not platform work | `test_tenancy_lifecycle.py` (Q97) | **[V]** |
| Deletion removes **every** row carrying the business's id (found from the catalogue; a canary row in every table, embeddings, a real populated bid with real foreign keys), removes its files, leaves another business byte-for-byte unchanged, re-enables every guard, rolls back whole on failure and retries, and leaves only a record of counts | `test_tenancy_lifecycle.py` | **[V]** |
| A real `pg_dump` restores into a scratch database and every business matches the fingerprint taken with the backup; damage or a doctored manifest is refused | `test_backup_restore.py` | **[V]** |
| **One business is restored from a backup while another keeps working**: rows, files and the audit chain match the fingerprint exactly; the other business (with work done after the backup) is untouched; nothing is overwritten; a failure part-way changes nothing | `test_backup_restore.py` (the drill) | **[V]** |
| A restore never resurrects access or in-flight work: no sessions or support grants; every user deactivated with an unusable password but one named owner who gets a new one; the release permission gone; the business back halted (kill switch and dry-run ON, channels off, jobs cancelled, WhatsApp un-verified); every bid whose send was approved but is not shown sent flagged for a person; all of it in both audit trails | `test_backup_restore.py` (an independent review found the first version restored a duplicate real send and old passwords; fixed and tested) | **[V]** |
| Backups are signed and come from one snapshot: a changed manifest, a re-signed dump, an unsigned backup, a damaged dump are all refused; a backup taken while a business is busy still matches itself; a dump that cannot restore leaves no scratch database | `test_backup_restore.py` | **[V]** |

### The browser, observability and delivery

| Claim | Evidence | |
|---|---|---|
| The session is an HttpOnly, strict-same-site cookie script cannot read; a change without the CSRF token is refused; signing out ends the session at the server | `frontend/e2e/01-session.spec.ts` (real Chromium) and `test_tenancy_api.py` | **[V]** |
| Scripts run only with the request's one-time nonce, no inline scripts, nothing violates the policy as the app runs; **HTML injected into the page (a script, an event handler, a `javascript:` link) does not run** | `frontend/e2e/02-csp.spec.ts` against a production build; `frontend/tests/csp.test.ts` | **[V]** |
| Login, the queue, the go/no-go approval, the final send gate in dry-run (a rehearsal; nothing sent), the roles, the platform area and cross-tenant attempts work end to end | `frontend/e2e/` (18 specs, real API on a throwaway database, as the unprivileged role) | **[V]** |
| Every request has an id in the response and on every log line (with the business's id, never a name or content); metrics are served only to the token holder, by route template, bounded; each alert rule names a metric that exists; a broken audit chain is detected, logged and counted | `test_observability.py` | **[V]** |
| The pipeline cannot be quietly weakened: the cross-tenant job runs the whole battery, the gate needs every job, deploys need CI, `main` goes to staging, production only by hand, migrations run first, images are not root and have health checks | `test_deployment_files.py` (reads the workflow and container files) | **[V]** (that the files say this) |
| Per-business usage for billing: half-open UTC periods that add up, an unpriced call is flagged and never counted as free, the platform total is the sum of the businesses, a business reads only its own, CSV cannot run a formula | `test_tenancy_metering.py` | **[V]** |
| Lint (with the security rules), formatting, frontend typecheck, lint (0 errors), tests, and production build | the final run, `PROGRESS.md` | **[V]** |

---

## Part 2. Known limits (so nobody finds them by surprise)

* **Q100 is strong evidence, not a proof.** The isolation depends on no outside text becoming SQL. Four independent checks make that very unlikely; a path nobody named and nobody read is still conceivable. A separate database per business would remove the question (a different design).
* **The overlap bit.** A business can no longer learn that another bids on the same tender (every bid is released by a person), but the registry matches on the solicitation number only, so a tender published under two numbers is not detected (Q32).
* **Backups outlive deletion (Q112).** Deleting a business is from the live database and store. Backups taken earlier still hold it until rotated out. Keep backup retention within the promise you make.
* **A restore cannot know whether a bid was delivered after the backup (Q110).** It halts the business and flags every bid whose send was approved but is not shown sent; a person must look in the sending mailbox. There is no forced password change on first login and no multi-factor sign-in (Q107).
* **A closed business cannot export (Q97).** Its export must be taken before it is closed; the close form asks who confirmed it.
* **Metrics come from the process that answers the scrape.** Request counters are per API process; with several processes each scrape sees one of them (the database-derived gauges, which carry the alerts that matter, are the same everywhere). Scrape each instance separately (Q114).
* **Browser coverage is Chromium only.** No screen-reader or cross-browser check was made.
* **Styles are not nonced (Q113):** `style-src 'unsafe-inline'` stays because React writes inline style attributes. Scripts are nonce-only.
* **The rate limiter is per process (Q16).**
* **Agent stale-write protection uses the application's clock** against the database's `updated_at` (Q111).

---

## Part 3. What needs live credentials or real systems (`[U]`): not verified, and how to verify it

| # | What | How to verify |
|---|---|---|
| 3.1 | **CI has never run.** The workflows, the gate, the Docker builds, `npm ci` on Linux, Playwright on Linux (`--with-deps`) | Push the branch to a **private** test repository (or open a draft PR); every job in **CI gate** must pass. Then set branch protection (4.A.9) and confirm a deliberately failing test blocks the merge |
| 3.2 | **The deploy workflow** and the Railway service names `govbid-api`, `govbid-api-staging` | Run it once to **staging** by hand; confirm migrations ran before the new code started |
| 3.3 | **Docker images** (never built here: no daemon) | `docker build -t govbid-api .` and `docker build -t govbid-web frontend`; run each; `docker inspect` shows a non-root user and a passing health check |
| 3.4 | **Migration 019 on a copy of a real populated database** (not needed if production starts empty, which is the plan) | `PLATFORM_OPERATOR_CHECKLIST.md`, Part 2 |
| 3.5 | **A real model.** Nothing model-facing has run against one: the classifier, requirement extraction, the writer, the qualification agent, prompt-injection resistance with a real model | A supervised pass on one non-sensitive tender with tiny budgets, reading the audit log (Operator checklist, Part 9) |
| 3.6 | **A real send.** The email adapter was tested against a real SMTP conversation on loopback only | One bid from a test business to **your own mailbox**, dry-run off, watched. Check the 10 MB limit, DKIM/SPF, the provider's rate limits |
| 3.7 | **A real alert** by email | `POST /api/notifications/test` with dry-run off. (WhatsApp is off for everyone; test it only if you ever turn it on) |
| 3.8 | **Metrics and alerts reaching a person** | Point a Prometheus at `/api/metrics`, load `ops/alerts.yml`, stop the worker, and see `JobsNotBeingTaken` fire |
| 3.9 | **A restore drill on a real backup** of the real database | `python -m govbid.ops.backup verify --backup DIR`, then `restore-tenant` for a test business into a copy |
| 3.10 | **Embeddings and the model provider's data residency** | Decide with the provider and your lawyer (Operator checklist 3.2) |
| 3.11 | **robots.txt / terms for CanadaBuys** (Q36, W25) | Legal review; until then document downloads are blocked and every tender goes to a person |
| 3.12 | **Screen readers and other browsers** | Manual |
| 3.13 | **Multi-process behaviour**: several API instances and workers sharing one database (the queue's leases and the per-process rate limiter) | Run two of each in staging and watch for duplicate work or surprise limits |

---

## Part 4. Going live

Everything not listed here keeps its safe default: dry-run on, budgets 0, unattended release off, WhatsApp off, nothing sent.

### A. Platform steps (you, once)

1. **Decide** the items in `PLATFORM_OPERATOR_CHECKLIST.md` Part 3, at least: the retention period and backup retention (3.4), robots.txt and document fetching (3.1), data residency (3.2). They are legal and policy decisions, not settings.
2. **Database.** Provision PostgreSQL 16 with `pgvector`. As the table owner:
   `DATABASE_MIGRATION_URL=postgresql://owner:...@host/db python -m govbid.db.migrate up` (migrations 000 to 020; run it twice, the second must change nothing; `python -m govbid.db.migrate status` shows nothing pending or drifted).
   Give the application role a login: `ALTER ROLE govbid_app LOGIN PASSWORD '...'`.
3. **Configuration** (`govbid/docs/env.md` has every setting): `APP_ENV=production`; `DATABASE_URL` as `govbid_app`; `DATABASE_MIGRATION_URL`; `CREDENTIAL_ENCRYPTION_KEY` (a Fernet key, kept apart from the database and from backups); `BACKUP_SIGNING_KEY` (signs backups; kept off the backup store); `LLM_MODEL`, `ANTHROPIC_API_KEY`, `EMBEDDING_PROVIDER`/`EMBEDDING_MODEL` and its key; `LLM_INPUT_USD_PER_MTOK`/`LLM_OUTPUT_USD_PER_MTOK`; `SESSION_COOKIE_SECURE=true`; `CORS_ORIGINS`; `TRUSTED_PROXY_HOPS`; `DOCUMENT_STORE_DIR` on a persistent volume; `METRICS_TOKEN`; `SCHEDULER_ENABLED=true` on **exactly one** instance (it runs the daily audit-chain check and the deletion sweep).
4. **Run it.** The API behind HTTPS (`uvicorn govbid.main:app`, or the image); the web app (`docker build --build-arg API_BASE_URL=https://... -t govbid-web frontend`); and the worker as its own process, `python -m govbid.orchestrator.worker`.
5. **Platform staff.** `python -m govbid.tenancy create-staff --email you@example.com`; sign in at `/platform`.
6. **Platform controls** (`/platform`, Controls): raise the daily token ceiling from 0 to a small number; leave the kill switch available; **confirm unattended release is OFF and WhatsApp is OFF**; set retention.
7. **Metrics and alerts** (Operator checklist 1.11): a scraper with `METRICS_TOKEN`, `ops/alerts.yml`, and a person who will see an alert.
8. **Backups** (1.13): schedule `python -m govbid.ops.backup backup --out DIR`, copy off the host, run `verify` on the first one.
9. **GitHub** (1.12): require **CI gate** on `main`, create `staging` and `production` environments with their own secrets, require a reviewer for `production`. Run the deploy workflow to staging.
10. **Prove isolation on the real deployment**: create two test businesses (below), sign in as each in a browser and confirm each sees nothing of the other; read both audit logs.
11. **First supervised live run**, in the order in Operator checklist Part 9 (one non-sensitive tender, tiny budgets, your own mailbox) before any real business.

### B. Per-business steps (for each business you onboard)

Done by you, then by the business with `TENANT_ONBOARDING_CHECKLIST.md`; the product shows the same list as the onboarding checklist.

1. **Create it** (platform staff only, there is no self-signup): `python -m govbid.tenancy create-tenant --slug my-business --name "My Business Ltd." --owner-email owner@their-domain.example`, or `/platform`, Businesses. It starts with dry-run ON, budgets 0, no channels, an empty knowledge base, autodrive off.
2. **Hand the owner their temporary password** by a channel other than a shared mailbox.
3. **The owner**, in the app: changes the password; enters and **verifies** the `legal_name` fact (exactly the registered name) and the business number; enters and verifies its rate card; sets the bid mailbox (host, login and password, **the legal name the mailbox belongs to**, the sending domain) and an alert address; sets small token budgets; leaves **dry-run on**; adds its people and **names who may release a bid** ("may release" in Settings, Team; the owner always can).
4. **Take one tender through draft and review in dry-run**; read the audit log. Then one bid through the final gate with dry-run **off** and the mailbox pointed at **your own address**; check what arrived. Only then point the mailbox at the real bid address.
5. **The business knows** that platform staff see none of its bid content unless its owner gives a read-only, time-limited grant (72 hours at most) that it can see used and take back; that it should **take its own export before it ever leaves**; and what the retention period is.
6. Unattended release does not exist for it (it is off platform-wide); every bid is released by a person.

### C. If something goes wrong

| Situation | Do |
|---|---|
| Anything unexpected is being sent or spent | The business's kill switch, or the **platform kill switch** (stops every business and ingestion at once); then read the audit logs |
| One business misbehaving or unpaid | **Suspend** it (`/platform`, Businesses): its users are locked out, its jobs and sends stop, staff keep no access |
| A business leaves | The owner takes an export; **Close** it (it asks who confirmed the export); it is deleted for good after the retention period; **reinstate** is possible until then |
| A business's data is damaged or lost | `python -m govbid.ops.backup restore-tenant --backup DIR --slug S --by YOU --reactivate-owner OWNER_EMAIL --owner-password-stdin`; confirm the owner's identity first; the business comes back halted and in rehearsal; **look in its sending mailbox for any bid listed as possibly sent** before turning it back on |
| An audit chain is reported broken (`AuditChainBroken`) | Stop and investigate before anything else: somebody changed history. Restore the database from a backup taken before it, and find out how |
| A migration fails during a deploy | The deploy stops before the new code starts; migrations are forward-only, so the way back is a restore, then a corrected migration |

---

## Part 5. Owner decisions still open

None of these blocks the code; each has a conservative default.

* **The retention period** (30 days) and **backup retention**, with your lawyer (Q97, Q112).
* **Whether to ever turn unattended release on** (Q95): not before legal advice and a decision about what two businesses on one tender are told.
* **A second staff approval for support access** (Q106); **multi-factor sign-in and a forced first-login password change** (Q107); **a database per business** if "no outside text becomes SQL" is not enough comfort (Q100).
* **robots.txt and automated document fetching** (Q36); **data residency** (Q8, Q40).
* **A closed business's export after the fact** (Q97): not built.
* **Billing** is out of scope: usage is recorded and reported (Q115), nothing is invoiced.

---

## Part 6. Reproduce the evidence

```bash
python -m ruff check . && python -m ruff format --check .          # includes the security rules
python -m pytest govbid -q                                          # the whole backend suite, real PostgreSQL
python -m pytest govbid/tests/test_tenancy_*.py govbid/tests/test_no_dynamic_sql.py \
  govbid/tests/test_backup_restore.py govbid/tests/test_draft_versions.py govbid/tests/test_hygiene.py -q   # what CI's cross-tenant job runs
cd frontend && npm run typecheck && npm run lint && npm test && npm run build
cd frontend && npm run e2e:install && npm run e2e                   # starts the real API and a production build itself
python -m govbid.tests.sqlscan                                      # every place SQL text is assembled (the reviewed list)
```
