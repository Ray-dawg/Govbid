# PROGRESS

Working rules: read `STATUS_REPORT.md`, this file, and `OPEN_QUESTIONS.md` at the start of every
session; do the next incomplete phase only; branch `phase-N-<name>`; stop when the phase's exit
criteria pass. `STATUS_REPORT.md` is the audit of the starting point and is not edited.

**Owner actions are filed in `PLATFORM_OPERATOR_CHECKLIST.md` (for the operator of the service) and
`TENANT_ONBOARDING_CHECKLIST.md` (for each business); every open question is marked PLATFORM, TENANT or OBSOLETE in
`OPEN_QUESTIONS.md`.** `DEFERRED_TO_DEPLOYMENT.md` is now a pointer to those. Each has a conservative default until
settled.

Evidence tags: **[V]** verified by running it here, **[R]** by reading code only, **[U]** could not be
verified in this environment.

## Phase list

| # | Phase | Status | Branch |
|---|---|---|---|
| 0 | Foundations (W2, W3, W20 part, W22, W23) | **Complete on its branch; not merged (nothing is pushed or merged to main)** | `phase-0-foundations` |
| 1 | Safety core (W4, W16, W17) | **Complete on its branch; not merged (nothing is pushed or merged to main)** | `phase-1-safety-core` |
| 2 | Orchestrator (W15) | **Complete on its branch; not merged (nothing is pushed or merged to main)** | `phase-2-orchestrator` |
| 3 | Ingestion (W5) | **Complete on its branch; not merged (nothing is pushed or merged to main)** | `phase-3-ingestion` |
| 4 | Documents and classification (W6, W7) | **Complete on its branch; not merged (nothing is pushed or merged to main)** | `phase-4-documents` |
| 5 | Requirements and bid/no-bid (W8, W9) | **Complete on its branch; not merged (nothing is pushed or merged to main)** | `phase-5-requirements` |
| 6 | Knowledge base, drafting, pricing (W10-W12) | **Complete on its branch; not merged (nothing is pushed or merged to main)** | `phase-6-knowledge-drafting` |
| 7 | Assembly and submission adapters (W13, W14) | **Complete on its branch; not merged (nothing is pushed or merged to main)** | `phase-7-submission` |
| 8 | Deadlines, notifications, tracking (W18) | **Complete on its branch; not merged (nothing is pushed or merged to main)** | `phase-8-tracking` |
| 9 | Frontend (W19) | **Complete on its branch; not merged (nothing is pushed or merged to main)** | `phase-9-frontend` |
| 9M | Multi-tenancy | **Complete on its branch; not merged (nothing is pushed or merged to main)** | `phase-9m-multitenancy` |
| 10 | Hardening, CI/CD, docs (W20, W21, W24, W26), plus the 9M follow-ups | **Complete on its branch; not merged** | `phase-10-hardening` |
| 11 | Shakedown: the images, CI on GitHub, the deploy review, a second factor | **Complete; pushed to GitHub; CI results below; not merged** | `phase-11-shakedown` |

## Phase 11: Shakedown

Branch `phase-11-shakedown` (on top of `phase-10-hardening`), **pushed to GitHub** as asked; nothing merged to `main`.
Scope: close the items listed as never run (the Docker images, CI on GitHub, the deploy workflow), add a second sign-in
factor, summarise Q111. No real send, no production credential, no remote database, nothing deployed. The only changes to the
GitHub repository were the branch pushed and a throwaway trial (below) that was fully removed; `main` was not touched.

### 1. The browser-suite test for a cross-tenant attempt

`frontend/e2e/03-cross-tenant.spec.ts` has four. The one that attacks by id is **"another business's bid, approval and
documents cannot be read, guessed or changed by id"**: signed in as business B it tries nine reads and changes against A's real
bid and pending final-send approval (read, sections, price, package, documents, write a section, approve, reject, switch on
autodrive), requires each to be refused, requires A's bid and approval to be unchanged, and requires a foreign id to look exactly
like a made-up one. The others: pages show only their own business's bids; an address edited to another's bid shows nothing; a
business session opens nothing on the platform side. **Correction made:** its title said "files", but it never attacked a file
download route (`/documents/{id}/download`, `/bids/{id}/package/files/{name}`); those are attacked in
`test_tenancy_files.py` (real database, two businesses, path-traversal attempts), not in the browser. The title now says
"documents". **[V]**

### 2. The Docker images, run for real

| Result | Evidence |
|---|---|
| Both images build first time. API uid 10001, worker the same image, web uid 1000, each with a health check | `docker build`, `docker image inspect`, `docker exec ... id` **[V]** |
| The stack from the images (database, migrations, the application's own login, API, worker, web; production settings, no waivers; dry-run on, budgets 0) passes **all the browser specs** | `scripts/e2e_images.py` locally; CI job *Browser end-to-end on the Docker images* **[V]** |
| Migrations 000-021 apply on a real `pgvector/pgvector:pg16` as the table owner | the compose run **[V]** |
| Database stopped under the running stack: API container unhealthy at ~90 s, worker at ~160 s, web stays healthy by design; all healthy again ~20 s after the database returned | timed drill **[V]** |

What running them found (the tests could not have): **(1)** the API image could not start, `httpx` and `cryptography` were
imported by the service but not in `requirements.txt` (now a test: `test_requirements.py`; CI loads the image's application);
**(2)** a worker started from the API image inherits a health check for a port it does not serve, and a worker that lost its
database looked healthy: it now leaves a heartbeat and has `--health`; **(3)** with the database stopped `/api/health` hung
instead of answering 503: bounded to 3 s; **(4)** the existing `docker-compose.yml` had never been run and could not work (its API
connected as the table owner): rewritten; **(5)** the web server forwards a client's `X-Forwarded-For` untouched, so one
"trusted hop" let a client choose its own rate-limit address: the compose stack uses 0 and the checklist now says what the
setting counts (my earlier note, "2", was wrong); **(6)** the containers' clock runs 2.7 s behind the host's, which broke my test
helper's use of the next code step (it now uses only the current one) and is a fair picture of real phones and servers.
Unpinned dependencies mean the image picked up much newer libraries than development had (Q118).

### 3. CI on GitHub

The branch was pushed and **CI ran on GitHub** (Ubuntu runners, Python 3.12, a `pgvector/pgvector:pg16` service, Node 22).
Its first run **failed**, which is the pipeline doing its job, and each failure was a real thing to fix:

| Run | What happened |
|---|---|
| 1 (`9d6fd4e`) | Backend failed at `ruff format --check` (two files I had edited after my last local format); **CI gate went red**, with *Docker images build* skipped because it needs the backend. Cross-tenant isolation, both browser suites and the frontend passed |
| 2 (`8fbf2f4`) | Backend: **1536 passed, 4 failed**: the OCR tests drew their scanned pages with `arial.ttf`, a Windows font. A test assumption, not a product defect: fixed with a fallback to a font Pillow ships |
| 3 (`bac0b2d`) | **Everything green:** backend **1540 passed** (6.5 min on Linux), **Cross-tenant isolation 288 passed**, frontend 238 tests, **browser suite 26 passed on the embedded stack and 26 passed on the Docker images**, *Docker images build* (non-root, health check, the image loads the application), and **CI gate** |

**The cross-tenant suite runs in CI, and a failure in it blocks a merge: shown, not assumed.** `main` has **no branch
protection and no rulesets today** (checked), so right now nothing on GitHub stops a merge there. To prove the mechanism without
touching `main`, a throwaway trial: a stand-in base branch protected the way `main` should be (requires **CI gate**), and a pull
request into it carrying one deliberately failing test named like a cross-tenant test. Result: *Cross-tenant isolation* failed,
*CI gate* failed, GitHub reported the PR `BLOCKED`, and `gh pr merge` answered "**the base branch policy prohibits the merge**".
(The first attempt failed at lint instead, since ruff rejects `assert False`: the trial test was made lint-clean so it failed in
the right job.) The trial PR, its protection and both branches were then deleted. **Putting the same rule on `main` is your
decision and a setting only an administrator can make; the command is in `PRODUCTION_READINESS.md`, "Deploying".** **[V]**

### 4. The deploy workflow: reviewed, not run

The exact list of what the owner must configure is in `PRODUCTION_READINESS.md`, Part 3 ("Deploying: what the owner must
configure"). The headline: it deploys **only the API** (not the web app, not the worker), builds from source on the host rather
than shipping the tested image, and assumes Railway for ports, volumes and health checks (none of which could be tried here); the
API and the worker need one document disk that two Railway services cannot share. One change made: production now deploys only
from `main`, whichever branch the button is pressed on (tested). **[R]** for the review, **[V]** for the guard.

### 5. A second factor (TOTP) with recovery codes

Required of every platform staff member, every business owner and everyone with the release permission. A password never makes
a session for them: it makes a sealed five-minute challenge, and the session exists only after a code. A code works once (two
requests at once, one wins); wrong codes lock like wrong passwords, on the signed-in routes too (the review that found that
also found that replacing the authenticator needed no fresh code: fixed, both); the requirement is checked on **every request**,
so naming someone a releaser ends their old session at once (a browser spec does exactly that story); the secret is sealed to
its owner, recovery codes are salted hashes; a restore brings no factor back.
**Losing a factor is not recoverable by a support grant:** the ways back are a recovery code, another owner of the same
business, or the operator at the command line (`python -m govbid.auth reset-mfa`, a name, a reason, how identity was confirmed,
both audit trails); no staff route touches a factor; a test gives staff a live grant and tries every route they have.
Evidence: `test_totp.py` (RFC 6238/4226 vectors), `test_mfa.py` (36 tests; three protections broken one at a time, the tests
failed each time), `test_backup_restore.py`, `frontend/tests/second-factor.test.tsx`, `frontend/e2e/06-second-factor.spec.ts`
(forced setup, single use, lock-out, recovery code, owner reset, staff, support grant). **[V]** Not verified: a real phone app.

### 6. Q111 in plain language

Written in `OPEN_QUESTIONS.md` 120 and `PRODUCTION_READINESS.md` Part 2: the same-agent exception lets one run of the writer
overwrite another's draft; no person's edit is lost and nothing approved changes silently; fixing it is a compare-and-set on the
version each run read, a few hours to a day. **[R]**

### Exit evidence

| Check | Result |
|---|---|
| Backend, whole suite, real PostgreSQL, Windows, Python 3.11, one uninterrupted run on a clean tree | **1540 passed in 1984 s, exit 0** (1447 at the end of Phase 10, plus 93) |
| The same on GitHub (Ubuntu, Python 3.12, `pgvector` service) | **1540 passed in 6.5 min**; *Cross-tenant isolation* **288 passed** |
| `ruff check .` and `ruff format --check .` | clean |
| Frontend typecheck, lint, unit tests, production build | exit 0; **0 errors, 31 warnings (unchanged)**; **238 passed** (212 at the end of Phase 10); build exit 0 |
| Browser suite on the embedded stack (real Chromium) | **26 passed** (18 at the end of Phase 10), locally and on GitHub |
| Browser suite **against the Docker images** | **26 passed**, locally (with the containers' clock 2.7 s behind) and on GitHub |
| CI on GitHub, the final run (`bac0b2d`) | all seven jobs green including **CI gate**; runs 1 and 2 failed for real reasons (above) |

Three browser-spec races found by running against slower stacks and fixed (all in the specs, none in the product): an
ambiguous "Email" locator, navigating before a sign-out had finished, and using a time step the server's clock may not have
reached. The second-factor code could be wrong by the clock of a phone half a minute off the server; nothing else depends on it.

### What was not verified

The deploy workflow and everything on its host (Railway); a real authenticator app; migration 019 on populated data; a real
model, mailbox and WhatsApp; multi-process behaviour; screen readers and browsers other than Chromium. `main` has no branch
protection (see CI above).

---

## Phase 10: Hardening, delivery, operations

Branch `phase-10-hardening` (on top of `phase-9m-multitenancy`, which is back at its accepted commit `6bd6ef5`; nothing
pushed or merged). Scope: the 9M follow-ups (confirm five requirements, six owner decisions, the SQL check, concurrency,
CSP, browser suite, restore drill, metering) and W20, W21, W24, W26, ending in `PRODUCTION_READINESS.md`. Nothing real was
reachable: no real send, no production credential, no remote database, no deploy, no GitHub run.

### Step 1: the five requirements 9M's summary did not mention

All five were already built. Two had a gap in their tests, now closed: **the hard stop when the sending mailbox's legal
entity differs from the package's** had no test of its own (six added; four fail when the checks are removed), and
**"a new business starts safe"** was tested only through a helper that grants budgets (now a test on a bare
`create_tenant`). Mailbox encryption and never-returned, the tenant filter inside the vector query (run as the table owner
so only the query's own filter protects it), the platform audit log and the HttpOnly cookie with CSRF were found with
tests. **[V]**

### Step 2: owner decisions

| Decision | Built | Evidence |
|---|---|---|
| Q95 unattended release off platform-wide | A platform switch, OFF, no business setting overrides it; the plan and `policy_release_allowed` both refuse; a held bid says the same words with or without an overlap | `test_tenancy_policy.py` **[V]** |
| Q97 close, export, delete after a platform-set period | `terminate / reinstate / delete`, retention 30 days fixed per business, one all-or-nothing database function (every row with the business's id from the catalogue, embeddings included), files removed after it commits, a record of counts left behind | `test_tenancy_lifecycle.py` (real populated businesses, a canary in every table, another business unchanged) **[V]** |
| Q98 WhatsApp off for businesses | A platform switch, OFF: nothing registered, routed or sent | `test_tenancy_policy.py` **[V]** |
| Q106 support grants | Owner-granted, read-only, 72 h (database constraint too), revocable, logged to both trails, nothing for a suspended or closed business | `test_tenancy_policy.py`, `e2e/05-platform.spec.ts` **[V]** |
| Q108 final send gate | The owner or a named person (`users.can_release`); every other path to a decision was searched | `test_tenancy_policy.py`, `e2e/04-roles-and-release.spec.ts` **[V]** / **[R]** |
| Q102 no file move | Documented (production starts from a fresh database); **migration 019 stays unverified on real populated data** | `OPEN_QUESTIONS.md` 102, `PRODUCTION_READINESS.md` **[U]** |

### Step 3: the work

* **Q100, no outside text becomes SQL** (`test_no_dynamic_sql.py`): a reviewed list of all 72 places SQL text is assembled (an independent reviewer read each: every value bound, every identifier from a constant or allowlist), a ban on the scope settings outside `db/`, no generic query tool or route, and injection payloads through every field of every agent tool and every parameter of every read route, with the schema, businesses, audit trail and role checked afterwards. Mutation-tested. **[V]** Not a proof (Q100).
* **CI** (`.github/workflows/ci.yml`): backend, a separate **Cross-tenant isolation** job, frontend, browser, Docker, and one **CI gate** that fails unless all passed; deploys need CI, `main` goes to staging, production only by hand, migrations first; images are non-root with health checks; ruff's security rules are on. `test_deployment_files.py` reads these files and fails if a net is removed. **[V]** that the files say this; **[U]** that GitHub and Docker run them (never run).
* **Stale draft saves** are refused (`expected_version`; one lock per business, bid and section; six simultaneous saves, one wins); an agent run will not overwrite what someone changed after it began. **[V]**
* **Nonce-based CSP** (no inline scripts; `proxy.ts`, every page rendered per request), proved in a real browser: HTML injected into the page does not run. **[V]**
* **Browser suite** (`frontend/e2e`, 18 specs, Chromium, the real API on a throwaway database as the unprivileged role, a production build): sign-in and cookie flags, CSRF, the CSP, cross-tenant attempts, the roles and the final send gate in dry-run (a rehearsal), the platform area. **[V]**
* **Backup restore drill** (`govbid/ops/backup.py`, a real `pg_dump`): one business restored from a signed, snapshot-consistent backup while another keeps working, rows, files and audit chain matching the fingerprint, nothing overwritten, a part-way failure changing nothing; **a restore never brings back access or in-flight work** (below). **[V]**
* **Usage metering for billing** (`tenancy/metering.py`, platform and per-business, JSON and CSV, a download on the platform usage screen): half-open UTC periods that add up, an unpriced call flagged and never free, a checksum. **[V]**
* **W24 observability:** request ids on responses and every log line (with the business's id, never a name or content), `/api/metrics` for a `METRICS_TOKEN` holder (bounded labels), `ops/alerts.yml` with a test that every rule names a real metric, a daily audit-chain check, a health check that reports what is set up without calling out. **[V]**
* **W20:** the suite uses a real PostgreSQL throughout and `test_hygiene.py` forbids `sys.modules` tricks and mocked databases. **W26:** README rewritten (it described Supabase), `CLAUDE.md`, the environment reference, `OPEN_QUESTIONS` 95 to 116 (six decided, eight added), and both checklists updated. **`PRODUCTION_READINESS.md`** written.

### Exit evidence: one uninterrupted run on commit `c1e6347` (working tree clean, nothing else running)

| Check | Result |
|---|---|
| Backend, the whole suite on a clean snapshot, real PostgreSQL | **1447 passed in 1366.55 s, exit 0** (1344 at the end of 9M, plus 103 new) |
| `ruff check .` (with the security rules) and `ruff format --check .` | clean, exit 0 |
| Frontend `tsc --noEmit` | exit 0 |
| Frontend lint | exit 0: 0 errors, 31 warnings (as before) |
| Frontend unit and component tests | **212 passed in 15 files** (184 at the end of 9M) |
| Frontend production build | exit 0 |
| Browser end-to-end suite (Playwright, Chromium; starts its own API and web server) | **18 passed**, exit 0 |

**[V]**. Two earlier runs in this phase found real problems, fixed before this one and kept here so the record is honest:
the first (`6ea9cb8`: 1442 passed, 3 failed) found the new public metrics route missing from the reviewed public-route list,
a metrics test that counted in a process-wide registry, and the route-closure test running into the general rate limit
now that there are more than 120 routes; the second (`69b487b`: 1446 passed, 1 failed, and the browser suite refused to
start) found a test that had not caught up with the stricter signature rule, and a leftover database from the previous
browser run (the stack now stops a stale one). None was a defect in what shipped, but each was a real failure.

### Findings fixed during the phase

* **Independent review of deletion, restore and the release gate** (a read-only agent, adversarial): found that a restore **brought back in-flight work and old credentials**: an approved-but-unsent bid could have been sent a second time, a rotated password and a revoked release permission came back. Now the business returns halted (kill switch and dry-run ON, channels off, jobs cancelled, WhatsApp un-verified), passwords unusable but one named owner's new one, and every approved-but-unsent bid is put in front of a person. It also found: files deleted before the database step (a reinstated business could lose its files), a `NOT VALID` support-grant rule that would have stopped legacy grants being revoked, closing a business was not atomic, a backup and its fingerprint came from different moments, a failed `pg_restore` left a scratch database, files restored after the commit could fail half-way, an unsigned dump could be trusted, TLS options were dropped, a section lock shared across businesses, and table locks taken in no fixed order. All fixed and tested except one noted in Q111 (two runs of the same agent).
* **Automated reviews of committed code (four):** a closed business's support grants and access (fixed, tested); unbounded metric label cardinality (bounded, tested); a restore bringing back sessions, grants and deactivated users (fixed, then superseded by the above); a signed installation accepting an unsigned backup and file names that could leave their directory (both closed, tested).
* **Found by this phase's own tests:** an approver could be given the release permission and silently lose it when set on a viewer (now refused); the SQL payload sweep first filled only required fields (now every field); the CSP injection test first created its script from trusted code, which `strict-dynamic` allows by design (now real parser-inserted HTML); the cross-tenant browser spec ran after the approvals it attacks had been decided (reordered).

### Deferred / not verified (full list: `PRODUCTION_READINESS.md` Part 3)

* **[U]** CI on GitHub, the deploy workflow, the Docker images (never built: no daemon), branch protection and environments in GitHub.
* **[U]** Migration 019 on a copy of a real populated database; a restore drill on a real backup; metrics and alerts reaching a person; several API instances and workers at once.
* **[U]** No real model, mailbox, WhatsApp account or provider was used. Nothing model-facing has run against a real model.
* **[R]** Q100 is strong evidence, not a proof. Backups outlive a deletion until rotated (Q112). A restore cannot know whether a bid was delivered after the backup (Q110). A closed business cannot export afterwards (Q97). No multi-factor sign-in or forced password change (Q107). Browser coverage is Chromium only; no screen-reader check.

### Owner actions

`PRODUCTION_READINESS.md` Part 4 (platform steps, per-business steps, if something goes wrong) and Part 5 (decisions still open:
the retention period and backup retention, whether unattended release is ever turned on, a second staff approval, multi-factor
sign-in, a database per business, robots.txt, data residency). The GitHub settings in Operator checklist 1.12 are the first things to do.

## Phase 9M: Multi-tenancy

Branch `phase-9m-multitenancy` (on top of `phase-9-frontend`; nothing pushed or merged). GovBid is now a service for
several businesses (tenants), each bidding under its own legal entity. Nothing real was reachable: no real send, no
production credential, no remote database, no deploy.

**Baseline first.** Before any change: one clean, uninterrupted full backend run, **1148 passed in 906.53 s, exit 0**
(this replaces the Phase 9 run that had one fixture timeout during a machine sleep). **[V]**

### Exit criteria and evidence

| Criterion | Result | How verified |
|---|---|---|
| Isolation enforced by the database | Every tenant-owned table has `tenant_id` and row-level security (the application role owns nothing, so it is bound by it); shared tender data is read-only to a business; the platform's own tables are closed to it. The application connects as `govbid_app` (not a superuser, `NOBYPASSRLS`, owns nothing) and refuses to start as any role row security does not bind (never in production). The tenant is set per transaction (`SET LOCAL app.tenant_id`) from the session or the job, never from a client value. No tenant set means no rows. | **[V]** `test_tenancy_isolation.py` (111), `test_tenancy_role.py` (21) |
| A cross-tenant suite that fails if a table is added without a policy | Every table is classified in `govbid/tenancy/registry.py` as TENANT, MIXED (shared when `tenant_id` is NULL, written only by platform work), SHARED, PLATFORM or SYSTEM, and the guard checks the policy each kind requires. Business B cannot read, list, change, insert as, or detect business A's rows in any table or through any route: a sweep over **every API route** (a route that is not swept must be explained), guessed identifiers, search, the copilot and file downloads. A viewer of B is just as blind, and A still sees everything the sweep hid from B (so the test cannot pass by hiding everything). | **[V]** `test_the_guard_fails_when_a_table_is_added_without_a_policy`; `test_tenancy_isolation.py`, `test_tenancy_routes.py` (4), `test_tenancy_api.py` (29), `test_tenancy_files.py` (14) |
| Tender text and a business's own upload each try to make an agent read another business's data, and fail | Tools are bound to one business when built; none takes a business or bid as an argument and every one rejects unknown fields; a model that names another business gets a refusal; a run built for one business cannot use a tool in another's scope; there is no run without a business; vector search filters by business in the query itself; what a run stores belongs to its business; the copilot answers from its own business's data only. | **[V]** `test_tenancy_agents.py` (10) with a scripted model (the only fake) |
| The application database role cannot bypass row-level security | It owns nothing, cannot take row security or a guard away, cannot hand out access, turning row security off for the table does not turn it off for this role, a connection that names no tenant sees nothing, and the application refuses to start as a role row security does not bind. | **[V]** `test_tenancy_role.py` (21) |
| Two businesses run the same tender through every stage in dry-run, concurrently, with different facts and rate cards; the overlap rule fires | Each business's model saw only its own marker facts and rates; neither's output, prompts, drafts, price or package contain a byte of the other's (every row of both businesses is scanned from an owner connection); the platform's registry records that both bid on the solicitation, neither is shown the other, and a bid that overlaps another is kept off the unattended path. | **[V]** `test_tenancy_pipeline.py` (6) |
| Suspend and both kill-switch levels stop in-flight jobs | A business's own kill switch, the platform's, and suspension each stop work already running, and a suspended business is not offered to a worker at all. | **[V]** `test_each_way_of_stopping_a_business_stops_work_already_running`, `test_a_suspended_business_is_not_offered_to_a_worker_at_all` |
| Files | Storage is `shared/ab/cd/<sha>` and `tenants/<id>/ab/cd/<sha>`; the tenant in the path is the scope's, never an argument; the same bytes from two businesses are two files; there is no URL to a file (downloads go through the API, which finds the row under row security first); a key is only ever a checksum. | **[V]** `test_tenancy_files.py` (14) |
| Controls at two levels | Per business: kill switch, dry-run, budgets, value cap, autonomous channels. Platform: a global kill switch and a budget ceiling over all businesses, both overriding. A new business starts with **dry-run on, budgets 0, no channels, an empty knowledge base and autodrive off**. The platform ceiling defaults to 0 too (OPEN_QUESTIONS 103). | **[V]** `test_tenancy_api.py`, `test_tenancy_pipeline.py` |
| Channels per business | Each business has its own bid mailbox, sending domain and alert recipients; the mailbox password is encrypted at rest (Fernet, the ciphertext names its tenant) and never returned by the API; a bid is sent only from the mailbox whose registered legal name is the one on the package (a mismatch is a hard failure). | **[V]** `test_tenancy_api.py` against a loopback SMTP server; **[U]** no real mailbox |
| Platform admin | Staff (own accounts, sessions and cookies) create, suspend and export a business and see usage, health and overlaps; no access to bid content without an active, time-limited, audited support grant. The platform audit log records admin actions and support access; a business reads its own audit log, tamper-evident per business (hash chain). | **[V]** `test_tenancy_api.py` |
| Frontend | Tenant-scoped sessions in an HttpOnly SameSite=Strict cookie with a CSRF double-submit token (OPEN_QUESTIONS 85 is resolved); owner screens for users and roles (owner / approver / viewer); an onboarding checklist (legal name, facts, rate card, mailbox, budgets); a separate platform admin area. | **[V]** frontend tests (184), the running dev stack (cookie login, CSRF 403 then 200, a business session gets 401 from the platform API, the second business sees no bids of the first) |
| Migration | Migration 019 turns the single operator's data into tenant number one, forward only. The audit chain still verifies and a new event extends it; controls, users, facts, rates and bids carry over; a business created afterwards starts empty and sees none of it. | **[V]** `test_tenancy_migration.py` on a hand-populated legacy database built from migrations 000 to 018; the dev database was migrated in place after a backup |
| Open questions classified; checklists rewritten | Every item 1 to 94 is marked PLATFORM, TENANT or OBSOLETE (counting items 95 to 108, which this phase added and all marked PLATFORM: 77 PLATFORM, 22 TENANT, 9 OBSOLETE). `DEFERRED_TO_DEPLOYMENT.md` is split into `PLATFORM_OPERATOR_CHECKLIST.md` and `TENANT_ONBOARDING_CHECKLIST.md` and is now a pointer. | **[R]** each claim checked against the code when written |
| Full run, in one uninterrupted pass on commit `e0cbaec` | **Backend 1344 passed in 1151.89 s (exit 0)** (the 1148 baseline plus 196 new tenancy tests). `ruff check .` and `ruff format --check .` clean. **Frontend: `tsc` clean; `eslint` 0 errors (31 warnings); 184 tests pass (13 files); strict `next build` passes.** The machine was kept awake for the run. | **[V]** |

### What changed

* **Migration 019** (`govbid/db/migrations/019_multitenancy.sql`, generated and checked in): tenants, platform staff,
  sessions and audit log, platform controls, the bid registry, support grants, WhatsApp numbers, per-tenant settings,
  channels and matches; `tenant_id` and policies on every table; per-tenant keys (audit chain, controls, bid state);
  SECURITY DEFINER helpers that each answer one narrow question (login lookup, is anyone else bidding, which business
  owns this number); triggers that stop a row pointing at a row its writer cannot see.
* **`govbid/db/scope.py` and `govbid/tenancy/`**: the scope, registry, service, channels, onboarding, support grants,
  platform auth, tenant settings (interest filter, minimum hours to close, alert level) and fan-out.
* **Pipeline split**: ingestion, parsing, classification and requirement extraction are platform work with no tenant
  (extraction is a pure function of the tender); matching tenders to a business, hard stops, drafting, pricing,
  packaging and sending are each business's own, in its scope.
* **API and UI**: cookie sessions with CSRF; roles; `routes_tenant`, `routes_platform`; owner and platform screens.
* **`scripts/dev_stack.py`**: two demo businesses and a platform staff account, connecting as `govbid_app`.

### Review findings found and fixed during this phase

Two automated reviews of the committed migration found real defects, both fixed and pinned by the migration test (each
fails against the previous migration): (1) documents unpacked from the operator's upload (`origin = 'archive'`) and
everything worked out over a public tender that carries a private document (requirements, extractions,
classification) stayed shared, so a new business could read text the operator had uploaded; (2) reassigning such a
tender's preparation to tenant one would have stopped the platform ever preparing it again (the table is keyed by the
tender alone), so the shared row is now dropped and made again from the public documents. Earlier in the phase: an
owner who was refused (weak password, duplicate email) used to leave a half-made business behind; a WhatsApp number was
routed by a business whose channel was disabled; legacy private tenders stayed shared; the append-only classification
guard blocked the backfill. Each has a test.

### Deferred / not verified

* **[U] Migration 019 on a copy of a real populated database.** It was tested on a hand-built legacy database and in
  place on the local dev database after a backup. A copy of the dev data directory did not start in the time allowed (the
  embedded server's start timeout, slow disk), so that route was abandoned; a copy of the real data is the operator's
  first step (PLATFORM_OPERATOR_CHECKLIST Part 2).
* **[R] Documents stored before tenancy are not moved on disk** (OPEN_QUESTIONS 102): reads fail closed until the
  operator moves them into `shared/` or `tenants/<tenant one>/`. Not scripted.
* **[R]** Isolation rests on the database role and a per-transaction setting. An attacker with arbitrary SQL as the
  application role could set the tenant himself; nothing builds SQL from a client value, but that is a reading, not a
  proof (100). Volume and timing are shared (101).
* **[U]** No real mailbox, WhatsApp account, model or provider was used; the email adapter has only talked to a loopback
  SMTP server. CI has never run. Screen-reader and cross-browser checks are not done (91).
* The same-tender overlap rule leaks one bit (a held bid says "platform policy: a person releases this bid") (95).
  Deletion and retention are not built, on instruction (97). No forced password change or multi-factor sign-in (107).
* A scratch mutation script committed by mistake in an earlier commit was removed.

### Owner actions for Phase 9M

* Decide the PLATFORM items in `OPEN_QUESTIONS.md`, in particular **95** (overlap policy), **96** (suspension),
  **97** (deletion and retention, filed as an owner decision), **98** (WhatsApp number verification), **104** (one shared
  model key), **106** (support grants) and **108** (roles).
* Work through `PLATFORM_OPERATOR_CHECKLIST.md`; each business then works through `TENANT_ONBOARDING_CHECKLIST.md`.
* To look at it yourself: `python scripts/dev_stack.py`, then `cd frontend && npm run dev`; sign in as
  `dev@example.test` or `other@example.test`, and as `staff@example.test` at `/platform` (the script prints the password).

## Phase 9: The web app (W19)

Branch `phase-9-frontend` (on top of `phase-8-tracking`; nothing pushed or merged). Nothing real was reachable: the app
was driven against a local dev stack (embedded PostgreSQL, synthetic "[DEMO]" tenders, the real API).

### Exit criteria and evidence

| Criterion | Result | How verified |
|---|---|---|
| The mock data is gone; every screen reads the real API | The prototype's `lib/data.ts` and all seven mock pages are deleted. `lib/types.ts` was written from real responses. Every failure is an `ApiError` shown with the server's own words and a retry; nothing turns an error into an empty state. | **[V]** walked through in a browser against the running backend; `npm run build` is strict (type errors fail it) |
| Login, with the session handled safely | Sign-in screen, session in `sessionStorage` only (never `localStorage`, never a URL), any 401 ends the session everywhere, a failed sign-in does not sign out a live one, polling stops on sign-out. | **[V]** `tests/lib.test.ts`, `tests/hooks-login.test.tsx` |
| Opportunities with classification | New `GET /api/opportunities` (one query: stage, how it is submitted, hard-stop verdict, waiting items, total; filters, search, sort, paging; search wildcards are letters). Screen with filters in the address, paging, and chips that say their meaning in words. | **[V]** `test_opportunities_api.py` (10) and the browser |
| Human queue / approvals | One decision UI for go/no-go, draft review and the final send: it sends the artifact hash it displayed, needs "I have read this", asks for feedback on a rejection, shows the exact email and files for a send, confirms a real send naming the address, treats anything that is not positively a rehearsal as real, and cannot be approved with no package details. A new version of the same approval is a new card (the tick never carries over). | **[V]** approval-card tests (17); four protections broken one at a time, all four caught; real approval driven in the browser (the audit log shows it) |
| Draft viewer/editor | Sections with status, issues and citations, an editor that never loses your text on a refusal and asks before you leave (including in-app navigation), refuses to "add" a section number that exists, warns when a newer version arrives; the price is built only from usable rate-card entries, the rate is never typed. | **[V]** browser + tests |
| Submission status | Package and plan in words (dry-run is a rehearsal), files, a person's uploads and waivers, every attempt with what its status really means (accepted by a mail server is not receipt by the buyer; a hand-off is a person's word), confirm / cancel behind dialogs. | **[V]** browser |
| Company facts | The knowledge base is filled in and verified here, with a checklist that ticks an item only when a VERIFIED, unexpired record backs it. | **[V]** browser |
| Controls | Kill switch, dry-run (needs a tick to turn off), budgets, unattended release (confirmed before saving a rule that widens what the system may do alone); a dialog acts on the direction chosen when it was opened. | **[V]** browser (the unattended dialog opened and cancelled: nothing saved) |
| Inbox, audit log, copilot, deadlines | Inbox with delivery state in words, channel readiness, test alert; audit log with chain verification; the copilot is read-only and shows the server's refusal (no model / budget) instead of failing. | **[V]** browser |
| Safe to serve | Strict CSP (own scripts and own origin only, no framing), no third-party analytics script, same-origin `/api` proxy, `X-Frame-Options`, `nosniff`, no referrer. The production build runs under it with a clean console. | **[V]** `next build` + `next start` + browser |
| Two independent reviews, and what they found | A first reviewer stalled and was retried as two narrower ones. Together they found 25 defects, all fixed or documented. Most important: (1) the "I have read this" tick carried over onto a NEW version of the same approval; (2) a second click after a successful approval reported a false refusal; (3) unattended release could be enabled with no confirmation; (4) a failed load showed "nothing is waiting on you"; (5) a compliance check that checked nothing showed green; (6) an unchecked `href` from feed data (`javascript:` would run); (7) "add a section" silently replaced an existing one; (8) wording that said nothing is sent without your approval, when an unattended-release rule you set can send; (9) a hand-off described with mail-server wording; (10) unsaved edits lost on in-app navigation; (11) a person's classification took effect with a pre-selected answer and no confirmation; plus smaller ones. | **[V]** `review-approval-card.test.tsx`, `review-lib.test.tsx` |
| Tests, lint, build | **62 frontend tests pass** (format, API client, router, hooks, login, approval card, guards). `tsc` clean; `eslint` 0 errors (28 warnings, mostly `any` in API-shaped types and one rule I downgraded on purpose, see `eslint.config.mjs`); strict `next build` passes. | **[V]** |
| Full backend suite | 1147 passed, 1 error. The error was a database connection timeout in one fixture (`test_submission_package.py::test_only_final_sections_go_in_and_an_unfinished_one_blocks_the_package`), during a run that took 8 h wall-clock (the machine was asleep part of the time). That file plus the new opportunities tests re-run alone: 49 passed. I did not repeat the full suite | **[V]** |

### What changed

* **Backend:** `GET /api/opportunities`; `GET /api/bids/{id}` now returns `autodrive`, `scope_status` and `notice_type`.
* **`scripts/dev_stack.py`:** a local embedded database, migrations, synthetic demo tenders and the API; refuses if
  `DATABASE_URL` is set. **`CLAUDE.md`** rewritten (it still described a mock-data prototype).
* **`frontend/`:** app shell and hash router; `lib/` (API client, session, hooks, types, formatting); screens in
  `components/pages/` and `components/bid/`; the approval card; Vitest + ESLint; security headers.
* Removed from the prototype and why: OPEN_QUESTIONS 86.

### Deferred / not verified

* **[U]** Only Chromium was driven, by me; no screen reader or automated accessibility audit; no committed
  end-to-end suite (the committed tests fake the HTTP boundary). Mobile gets a menu, not a mobile design (90, 91).
* **[R]** Draft saves have no version check (92); "mark all read" is global (93); resolving an item can restart work (94).
* **[U]** Nothing was run against a real model, so the copilot's real answers, the intelligence screen with data, and
  the model-assisted requirement extraction have never been seen on screen.
* CSP still allows inline scripts (Next's bootstrap); a nonce policy is Phase 10 (88).

### Owner actions for Phase 9

All filed in `DEFERRED_TO_DEPLOYMENT.md` (Part 9): session transport (85), anything you want back from the prototype
(86), `API_BASE_URL` (87), phone use (90). To look at it yourself: `python scripts/dev_stack.py`, then
`cd frontend && npm run dev`, and sign in with the account the script prints.

## Phase 8: Deadlines, notifications, tracking (W18)

Branch `phase-8-tracking` (on top of `phase-7-submission`; nothing pushed or merged). Nothing real was sent:
alert email has only talked to a SMTP server this machine starts on 127.0.0.1, and WhatsApp only to a local HTTP
stand-in for Meta's API.

### Exit criteria and evidence

| Criterion | Result | How verified |
|---|---|---|
| Deadline tracking (W18) | A bid you have said yes to and not yet submitted raises one reminder as its closing time first falls inside each of 168 / 72 / 24 / 4 / 1 hours (`DEADLINE_REMINDER_HOURS`). Only the tightest threshold already passed fires; a moved closing time starts the ladder again; a bid waiting on a decision only you can make is one step more urgent; a closing time that passed with the bid unsubmitted is said once, urgently. | **[V]** `test_tracking_deadlines.py` (24) |
| Outbound notifications, safely | Every alert is in an in-app inbox first. It ALSO leaves by email / WhatsApp only if a recipient is set (settings only), dry-run is off, the kill switch is off and it is severe enough; the attempt is audited BEFORE it is made (a failed audit write means nothing is sent); the kill switch is looked at again at the last moment; "refused before accepted" is retried 3 times, "unknown" (connection died mid-send, WhatsApp 5xx) is never retried; a daily cap bounds ordinary alerts and a ceiling bounds urgent ones; stale or out-of-date alerts are never sent late. The database itself refuses to start a send while dry-run or the kill switch is on. | **[V]** `test_tracking_delivery.py` (40), `test_tracking_review.py` |
| What a person is told | Open human-queue items, pending approvals, tender amendments / closing-time moves / cancellations (stronger once you have submitted), every submission outcome (rehearsed, sent, handed off, refused, unknown), no acknowledgement after 24 h, no outcome after 30 days, award notices, intelligence ready. Level-triggered: any number of passes, each thing said once. | **[V]** `test_tracking_events.py` (31), the real Phase 7 flows feed the submission alerts |
| Post-submission status tracking | Append-only outcomes for submitted bids. A person records acknowledged / clarification / shortlisted / won / lost / withdrawn / note (a verdict needs a reference or a note). The system records only facts, once each: the feed says the tender was cancelled; an award notice names the solicitation (compared to your verified legal name by spelling only). It NEVER decides a win or a loss, and the database refuses any other source writing one. A person's verdict outranks a fact whatever the dates. | **[V]** `test_tracking_outcomes.py` (33) |
| `AwardIntelAgent` wired (W18) | On demand, for a submitted bid, as a queued job through the normal agent loop (kill switch and budgets before every model call, every call audited). Read-only; given the title / department / NAICS / solicitation number and never tender text; can finish only with a validated `IntelligencePackage` (dated, small samples flagged); anything else stores nothing. Nothing in drafting, pricing, bid / no-bid, assembly or submission reads it (a test greps the code). | **[V]** `test_tracking_intel.py` (21), with a scripted model (the only fake) |
| API | deadlines, inbox (list / unread / mark read), channel readiness (masked, with the reason), test alert, manual sweep, bid tracking, record outcome, request / read intelligence. All behind the session. | **[V]** `test_tracking_api.py` (26) |
| An independent review, and what it found | A reviewer who had not written the code found nine real defects, all fixed and pinned: (1) going live silently dropped alerts still open (rehearsed in dry-run, or raised before a recipient was set); (2) alerts held by the kill switch were flushed out as news when it lifted; (3) a WhatsApp 5xx was treated as "not sent" and retried; (4) a source of endless urgent events was unbounded; (5) a notification that could not be written was reported as a clean run; (6) each sweep cost a transaction per known item; (7) a feed cancellation could outrank a person's verdict, outcomes could be deleted and the database did not enforce dry-run / kill switch for alerts; (8) one odd row (a NaN award value) stopped all later facts; (9) a crashed intelligence job raised a misleading item in the human queue and a worker that lost its lease still stored a package. Two more defects were found by my own tests before that: a NUL byte in a tender title broke publishing for every alert after it, and delivery could deadlock a busy connection pool. | **[V]** `test_tracking_review.py` |
| The tests have teeth | Thirty-eight protections broken one at a time (dry-run ignored, kill switch ignored in the loop / in the claim / at the last moment, unknown outcome retried, caps, audit failure swallowed, header injection, recipient from the database, WhatsApp refusal or 5xx mishandled, allowlist, reminder ladder and keys, verdict / submitted-bid guards in the database, intel gates, stale alerts, re-arm, lease fence, and more): all thirty-eight caught by a failing test. First pass caught 33; the five survivors were gaps in MY tests (an overlapping check, a test that swallowed the error it provoked, a mutation pattern gone stale) and each got a real test, then was caught. A run counts as a catch only if tests ran and failed (exit 1), not if pytest could not start. | **[V]** script not committed |
| Full suite | **1137 passed, 1 failed in one process against real PostgreSQL (831 s), up from 940 (+198 new Phase 8 tests).** The one failure was the hygiene test, which requires every setting to be documented: `NOTIFY_MAX_AGE_HOURS` (added during the review fixes) was not. It is documented now and that test passes (re-run alone; the full suite was not re-run for a documentation-only change). `ruff check .` and `ruff format --check .` clean. | **[V]** |

### What changed

* **Migration 018**: `notifications` (content never rewritten; read once), `notification_deliveries` (guarded
  transitions; an attempt is counted when it starts; nothing starts sending while dry-run or the kill switch is
  on), `bid_outcomes` (append-only, undeletable; only a person writes a verdict or a response; only submitted
  bids), `bid_intel` (advisory), job kind `intel`, an index for matching award notices.
* **`govbid/tracking/`**: `notify` (inbox, text hygiene), `deliver` (the only code that sends an alert),
  `deadlines`, `events` (the scans), `outcomes`, `intel`, `sweep`.
* **Shared plumbing**: `smtp_transfer` extracted from the Phase 7 email adapter (bids and alerts now share one
  tested NotSent / Uncertain path); `send_text_checked` in the WhatsApp service (the old `send_text_message`
  logs a failure and returns normally, so it cannot be used to know whether anything was sent); the worker runs
  the sweep every `TRACKING_SWEEP_SECONDS`; `AwardIntelAgent` now takes a typed output model and its prompt says
  how to finish.
* **API**: `govbid/api/routes_tracking.py`. **Config**: `NOTIFY_*`, `DEADLINE_REMINDER_HOURS`, `TRACKING_SWEEP_SECONDS`,
  `ACK_EXPECTED_HOURS`, `OUTCOME_FOLLOWUP_DAYS`, `WHATSAPP_API_BASE` (documented in `.env.example`, `docs/env.md`).
* Existing tests changed: none (one new setting-driven behaviour, the worker sweep, is invisible to them).

### Deferred / not verified

* **[U]** Nothing has reached a real inbox or phone (OPEN_QUESTIONS 82). First live test:
  `POST /api/notifications/test` to your own address with dry-run off.
* **[U]** WhatsApp proactive alerts need a Meta-approved template outside the 24-hour window; not built (73).
* **[U]** The award-notice source (`AWARDS_SCRAPE_ENABLED`) has never been checked against the live site, and no
  real language model has run the intelligence agent (79).
* Not built: reading the buyer's replies from a mailbox (78); a UI for any of it (Phase 9).

### Owner actions for Phase 8

1. Read OPEN_QUESTIONS 72-84. Decide: WhatsApp alerts (a template, 73) or email only; whether UTC times are fine (76).
2. When ready, set `NOTIFY_EMAIL_TO` (and `NOTIFY_FROM` or use `SUBMISSION_FROM`) plus the `SMTP_*` account;
   alerts stay in the inbox until then. Keep dry-run on until `POST /api/notifications/test` has been seen to
   reach your own mailbox.
3. Run the worker (`python -m govbid.orchestrator.worker`) or set `WORKER_ENABLED`: with no worker nothing is watched (81).
4. Record what buyers tell you (acknowledgements, verdicts) through the app; the system will not guess (77, 78).

## Phase 7: Assembly and submission adapters (W13, W14)

Branch `phase-7-submission` (on top of `phase-6-knowledge-drafting`; nothing pushed or merged). Nothing real was
sent: the email adapter has only talked to a SMTP server this machine starts on 127.0.0.1.

### Exit criteria and evidence

| Criterion | Result | How verified |
|---|---|---|
| Assembly from final, verified content only (W13) | The package is a proposal PDF from FINAL sections, a price PDF from the verified rate card, and files a person supplied (forms are never filled in or signed by the system). It is blocked, with the reason, by: a section that is not final or carries an open issue, an unusable or changed rate or fact, no verified legal name (never a placeholder), a mandatory form with no file and no reason it does not apply, a bad or lying file name or type, a PDF that will not open, macros, a file or an encoded message over the limit, the real page count over the tender's limit, a format the tender insists on. Versioned and append-only; the same inputs make one version. | **[V]** `test_submission_package.py` (39), `test_submission_api.py` (8) |
| An adapter may send only if its channel is enabled and the value is within the cap; otherwise it stops at the final gate (W14) | Default (your settings): nothing goes without a person. Unattended release needs the kill switch off, dry-run off, the channel listed, a cap above 0, a known value at or below it (largest of price, estimated value and any stated amount), the bid opted in and eligible, and nothing open in the human queue; each missing condition is a test. The decision is recorded as the actor `policy:unattended-release` and the **database refuses** it unless the owner's settings allow it at that moment; the worker re-checks at send time. | **[V]** `test_submission_flow.py` (unattended section) |
| A final approval gate that means something | READY -> SUBMITTED is a gate (`submission`, rejection returns to REVIEW with feedback). The approval is bound to the package hash, the channel, the address, the draft, the price and whether the run is real or a rehearsal. Approving does NOT move the bid: a `submit` job does, only after a live send, and the database refuses `submitted` without a sent live submission. | **[V]** |
| Dry-run and a test harness for receipts | Dry-run approval = rehearsal: the exact email that would go is kept as evidence, nothing is sent (a test counts the messages a loopback server received: zero), the bid stays at READY, the approval is spent, and a real send needs a new approval. The email adapter is tested against real SMTP conversations: accepted, refused recipient, rejected message, a server that hangs after receiving the message, no server. | **[V]** `test_submission_adapters.py` (27) |
| Never twice, never silently | One live attempt per bid (unique index) recorded BEFORE the send; a send of unknown outcome keeps its slot, raises a queue item, is never retried, and only a person can say it was sent (with a reference) or cancel it; a crash mid-send becomes `unknown`, not `failed`. Two workers racing send once. | **[V]** |
| Never automate a portal | No adapter for Ariba, Connect or any portal; a test fails the build if a browser-automation library is imported anywhere; third-party, French-only, document-incomplete and no/many-address tenders take the `manual` channel: the finished package is handed to a person, who submits it and confirms with the reference they were given. | **[V]** |
| The tests have teeth | Fourteen protections broken one at a time (dry-run ignored, artifact check, kill switch, uncertain-as-failed, unattended always allowed, the HITL exclusion, the `submitted` guard, the policy guard, unencrypted SMTP, adapter mode check, unfinished sections, missing legal name, closing-time margin, blocked package ignored): all fourteen caught (one first "caught" only because my mutated SQL was malformed; redone properly and caught). | **[V]** script not committed |
| An independent review, and what it found | A reviewer who had not written the code read it against the owner's rules and found seven real gaps, all now closed and pinned: (1) the approval did not cover every INPUT of the package (a form withdrawn, a legal name un-verified or a limit changed after approval would still have gone out) - it now covers a digest of all of them; (2) the kill switch and dry-run were not looked at again between recording the attempt and sending - they are, at the last moment; (3) a slow send flagged "unknown", then cancelled by a person, then completing could be lost and sent a second time - now it is recorded loudly, blocks any release, and cannot be cancelled while its job runs; (4) a rejection could strand a bid whose send was in progress; (5) the database let a submission be recorded as already sent, for a superseded package, or under a policy that no longer applied, and its stage guard could pick the wrong approval; (6) the size estimate ignored MIME line breaks (a final size check was added too); (7) a supporting file satisfied a mandatory form. It also led to restricting unattended release to `.gc.ca`/`.canada.ca` addresses. | **[V]** `test_submission_review.py` (14); eleven more protections broken one at a time, all caught |
| Full suite | **940 passed, 0 failed** in one process against real PostgreSQL (568 s), up from 792 (+149 new: 39 package, 27 adapter, 8 file-upload API, 61 flow, 14 review-fix; minus the one gate-matrix row that moved to a stricter test). `ruff check .` and `ruff format --check .` clean. | **[V]** |

### What changed

* **Migration 017**: `submission_packages` (append-only) and its view, `bid_attachments` (a person's files and
  waivers, deactivate-only), `submissions` (one row per attempt, immutable authorisation, guarded transitions, one
  live attempt per bid), the stricter `submitted` guard, the policy-approval guard, job kind `submit`, audit type
  `submission`.
* **`govbid/submission/`**: `checks` (pure), `render` (PDFs), `package`, `plan` (channel, destination, value,
  mode, unattended), `service` (prepare, release, confirm, cancel, sweeps, policy release),
  `adapters/` (`base` with the unforgeable `Authorization`, `email`, `manual`, `rehearsal`).
* **Engine/worker/HITL**: READY runs assembly and asks for the gate; the worker acts on approved submissions
  (`submit` jobs, a level-triggered sweep, recovery of interrupted sends); HITL never applies an approved
  submission and makes the clean sections final when the review gate is approved.
* **API**: package (build, read, download a file), attachments (upload, waive, deactivate), submission status,
  confirm, cancel. **Config**: SMTP and limits (documented in `.env.example` and `docs/env.md`).
* Existing tests changed only where they pinned "nothing can run from READY": the transition table, advance at
  READY, the Phase 2 pipeline test (READY now assembles and, for a bid with no legal name, is blocked), an
  unknown job kind (`submit` is now a real kind), the gate matrix (the READY row moved to a stricter dedicated test).

### Deferred / not verified

* **[U]** No real SMTP provider, no real tender address, no real send (OPEN_QUESTIONS 71). First live test: your
  own mailbox, dry-run off, one bid, watched.
* **[R]** The tender's size and format sentences are read by regex (66); the 10 MB default is an assumption.
* Not built: reading buyers' acknowledgements, deadline reminders and notifications (Phase 8); a UI for any of it
  (Phase 9); malware scanning of uploads (70).

### Owner actions for Phase 7

1. Read OPEN_QUESTIONS 61-71. Confirm that email-only automation and a manual hand-off for everything else is
   what you want (61), and that the company's legal name should come from a verified fact (65): enter and verify it.
2. Give the system a mailbox to send from and an SMTP account when you are ready (`SMTP_*`, `SUBMISSION_FROM`,
   optionally `SUBMISSION_COPY_TO`); until then no bid can be sent and live mode refuses to ask for approval.
3. Leave unattended release off (67) unless you want it; if you do, list `email` in `autonomous_channels` and set a cap.
4. Say whether the old Word/Excel `assembly_service` should be deleted (64).

## Phase 6: Knowledge base, drafting, pricing (W10, W11, W12)

Branch `phase-6-knowledge-drafting` (on top of `phase-5-requirements`; nothing pushed or merged). Exit
criterion from the brief: *a test proves an unverified fact cannot appear in a draft.*

### Exit criteria and evidence

| Criterion | Result | How verified |
|---|---|---|
| An unverified fact cannot appear in a draft | `test_an_unverified_fact_cannot_appear_in_a_draft`: citing an unverified fact is refused and nothing is stored; a verified fact is rendered as its own words, with a hash of what it said; the same claim written as prose, or paraphrased, becomes a blocking `unsupported_claim`; withdrawing or editing a fact removes it from every later draft and from readiness; and no stored non-blocking section contains an unverified statement. | **[V]** `test_kb_drafting.py` |
| Verified, sourced, expiring facts (W10) | `kb_facts` and `rate_card`: created unverified, verified only by a person with a source (database CHECK), editing what a verified record says un-verifies it **in the database** (trigger, so a raw UPDATE cannot skip it), expiry and retirement make it unusable, append-only history, audit events. Admin API for facts and rates. No agent has any tool that writes either. | **[V]** |
| Drafting: citations, NEEDS INPUT, page limit (W11) | Facts only by `[[fact:id]]`; uncited claims and `[NEEDS INPUT]` block; a section with issues is a draft (database CHECK); before review and again before the final gate the draft must have no blockers, every cited fact still verified and unchanged, the tender's page limit respected, and a price; otherwise BLOCKED with one self-closing queue item. The review approval now covers the price and the cited-fact hashes. | **[V]** |
| Pricing from the rate card only (W12) | Price = verified rate x quantity, to the cent, computed by the system; the agent/person chooses entry and quantity, never a rate; no usable entry means no price and a queue item; database refuses a "ready" price with no lines/total or a `needs_input` one with a total. STATUS section 6 item 18 moves from deferred to fixed. | **[V]** |
| The tests have teeth | Ten protections broken one at a time (citing an unusable fact, the prose check, rendering the model's raw text, noticing a changed fact, noticing a withdrawn fact, pricing from an unverified rate, the engine's draft gate, verifying without a source, the page limit, malformed citations): all ten caught. | **[V]** script not committed |
| Full suite | **792 passed, 0 failed** in one process against real PostgreSQL (552 s), up from 746 (+46). `ruff check .` and `ruff format --check .` clean. After an automated security review: a citation now exempts only the cited statement, not the words around it; the approval snapshot includes the current usable state of every cited fact and priced rate (so an expiry or withdrawal makes an earlier approval stale); and readiness re-checks that a price's rates are still usable and unchanged and that the tender has not been amended since. | **[V]** |

### What changed

* **Migration 016**: `kb_facts`, `rate_card`, `kb_events`, `price_proposals`, the un-verify-on-edit trigger, the
  `kb_usable_facts` / `rate_card_usable` / `current_price_proposals` views; `proposal_sections` gains cited fact
  ids and hashes, issues and a blocking flag (with CHECKs).
* **`govbid/kb/`** (service, pricing), **`govbid/drafting/`** (claims, readiness), **API** `/kb/facts`, `/kb/rates`,
  `/bids/{id}/sections`, `/readiness`, `/price`.
* **Agent policy** (reviewed, pinned in `test_tools.py`): the writer reads `list_company_facts` instead of the
  unverified profile; the pricing agent loses the benchmark tools and gets `list_rate_card` and
  `propose_price_lines`; `save_proposal_sections` now renders and verifies.
* **Hard stops** (Phase 5) now read company facts from the knowledge base, not the old profile row.
* **Engine**: the drafting and review stages are gated on readiness.
* Existing tests changed only to start a bid with a price (and a draft where it starts at drafting or review),
  the pinned tool policy, and the Phase 5 company-fact tests, which now create and verify knowledge-base records.

### Deferred / not verified

* **[U]** The writer and pricing agents have only run against a scripted model (OPEN_QUESTIONS 58).
* **[R]** The prose check is regex: it blocks the obvious ways to slip in a claim and can miss a cleverly
  worded one; it is a backstop to the verified-facts rule and the review gate (OPEN_QUESTIONS 54).
* The knowledge base and rate card are EMPTY (53): nothing can be drafted with a company claim or priced until
  you enter and verify records. No UI until Phase 9; no expiry warnings until Phase 8; one admin can verify what
  they entered (59).

### Owner actions for Phase 6

1. Read OPEN_QUESTIONS 53-60. Enter and verify the company's facts and rates through the API (53), including the
   Indigenous-business status and whether the certification list is complete, which also settles Phase 5's questions.
2. Say whether you want a second verifier (59) and whether the old benchmark library should be deleted (56).

## Phase 5: Requirements and bid / no-bid (W8, W9)

Branch `phase-5-requirements` (on top of `phase-4-documents`; nothing pushed or merged).

### Exit criteria and evidence

| Criterion | Result | How verified |
|---|---|---|
| Deterministic hard stops before any model | Scope, tender not open, **any security requirement (owner: excluded)**, deadline under 72 h, value over the unattended cap, set-aside and certification the company is *verified* not to meet; NEEDS_INPUT for undecided scope, unread documents, missing value (when a cap is set) and any company fact that is not verified. PROCEED only when none apply. A pure function, tested row by row, and on real notices. | **[V]** `test_bid_hardstops.py` (38) |
| The model is never consulted at a hard stop, and cannot undo one | The engine evaluates the stops at the discovered stage first; a stop returns `BLOCKED` (job finished, not retried, nothing drives on, no approval, queue item raised). The qualification model runs only after PROCEED and its recommendation is kept on the bid; the approval is still the person's. | **[V]** `test_no_model_is_asked_at_a_hard_stop_...`, `test_a_blocked_job_is_finished_...`, `test_the_model_runs_after_every_stop_has_passed_...` |
| Decision persisted, auditable, traceable | Append-only `bid_decisions` with the stops, the quotation, every fact read, and the controls applied; the database refuses a PROCEED with a stop, a NO_BID with no reason, and any update. Re-evaluating costs nothing and writes only on change; a tender flips to NO_BID by itself as its deadline nears or the cap changes. | **[V]** `test_bid_decision.py` |
| Requirement extraction with enforced structure and validation | By rules (free, every prepared tender): numbered M / R criteria with points, clearances, certifications, forms, insurance, bid validity, each stored with document, page and the verbatim words (the database refuses a rules or model row without its quotation). The model stage is typed (`submit_result`, no tools), every item must quote its window word for word, any unverifiable item, failure, injection flag or window overflow marks the extraction INCOMPLETE. | **[V]** with real documents and a scripted model; **[U]** real model |
| Real feed | The hard stops evaluated over the 725 tenders open on 2026-11-30 in 5 s: 131 NO_BID (98 deadline, 38 clearance), 594 NEEDS_INPUT, 0 PROCEED (every one has unread documents because downloads are blocked, OPEN_QUESTIONS 36 and 47); 139 criteria and facts extracted by rules; audit chain intact. | **[V]** one-off script (not committed) |
| The tests have teeth | Ten protections broken one at a time (clearance stop, unverified-facts handling, deadline minimum, unread-documents question, value cap, the model gate in the engine, `BLOCKED` job handling, autodrive switch-off, model quote verification, write-only-on-change); every one is caught. | **[V]** script not committed |
| Full suite | **746 passed, 0 failed** in one process against real PostgreSQL (426 s), up from 673 (+73). `ruff check .` and `ruff format --check .` clean. After an automated security review the stops were hardened: the cap is compared with the largest value anything states, the closing time is the earlier of the column and the feed's own record, and the stops are re-checked at every stage (the 72-hour minimum applies only to starting a bid). | **[V]** |

### What changed

* **Migration 015**: `requirements` gains category, origin (rules / model / agent / manual), criterion id, source document,
  page and quotation, with a CHECK that rules and model rows carry their quotation; `requirement_extractions`;
  append-only `bid_decisions` with CHECK constraints and a `current_bid_decisions` view.
* **`govbid/bidding/`**: `facts.py` (what a tender says, with quotations: found generously for clearance, strictly
  for set-asides), `criteria.py`, `hardstops.py` (the decision table), `service.py` (evaluate, persist, queue),
  `extractor.py` + `govbid/prompts/extractor.md` (typed, verified model stage), `requirements.py`.
* **Engine**: new `Outcome.BLOCKED`; the hard stops run before the qualification agent; the agent's go/no-go and
  score are kept on `bid_state`. **API**: requirements, extraction, decision, evaluate, scope decision.
  **Preparation** (Phase 4) now also extracts requirements and, for tenders that could be bid on unattended,
  evaluates the stops.
* Existing tests changed only to start from a bid that clears the hard stops (`make_biddable`, used by the
  stage-machinery tests), plus the migration test's table list.

### Deferred / not verified

* **[U]** The model stages (requirement extraction, qualification) have only run against a scripted model.
* **[R]** Fact extraction is regex over text: recall was checked by reading the real hits (and a false clearance
  caused by a French heading and one by the word "reliability" were fixed), not measured against a labelled set
  as classification was. A missed clearance still meets the approval gates later; a false one costs an opportunity.
* **[R]** The estimated value is a weak signal (OPEN_QUESTIONS 50). No override of a hard stop (51).
* Not built here: consolidating the DecomposerAgent's rows with the extracted ones, and feeding requirements to
  drafting (Phase 6); the verified company knowledge base (Phase 6).

### Owner actions for Phase 5

1. Read OPEN_QUESTIONS 45-52. Confirm the 72-hour minimum and the exclusion list (45), and say if you want an override (51).
2. Tell me whether the company is an Indigenous business under PSIB and which certifications it holds, so they can
   be verified and recorded (46); until then every tender that needs one is a question.
3. Decide how tender documents are to be obtained (Q36): nothing reaches PROCEED while documents are unread.

## Phase 4: Documents and classification (W6, W7)

Branch `phase-4-documents` (on top of `phase-3-ingestion`; nothing pushed or merged). Exit criterion from
the brief: *at least 30 real fixture tenders across all classes, zero third-party or unknown classified
DIRECT, with a precision/recall report.*

### Exit criteria and evidence

| Criterion | Result | How verified |
|---|---|---|
| >= 30 real fixture tenders across all classes | **85 real notices** (rows byte for byte from the 2026-11-28 feed): a 45-notice development set covering DIRECT 8, ARIBA 6, CONNECT_BRU 6, OTHER 6, UNKNOWN 19, and a 40-notice **blind holdout** drawn at random and labelled before the classifier saw it. Labels are mine, from reading each notice (OPEN_QUESTIONS 42). | **[V]** `test_classification_report.py` |
| Zero third-party / unknown classified DIRECT | **0 of 85** on both sets. The same property is enforced by the database: an eligible row that is not DIRECT, has an unread document, or has a blocker is refused by CHECK constraints, and `autodrive` is refused by a trigger unless the current classification is eligible. | **[V]** `test_no_tender_is_called_direct_that_a_person_did_not_call_direct`, `test_the_database_refuses_...` |
| Precision / recall report | `govbid/docs/classification_report.md` (a test fails if it is stale). Development set: DIRECT precision 100% / recall 88%, every third-party class 100% / 100%. **Blind holdout, first run, before any change: 39 of 40 right; DIRECT 4 of 4 precise, recall 80%; the one miss is a notice naming two addresses, sent to a person by design.** The development figures are optimistic (rules were tuned on this feed); the holdout is the honest estimate, and it is small and mostly UNKNOWN. | **[V]** |
| Documents: download, parse PDF / DOCX / XLSX / ZIP, OCR | Real recorded PDF (1 to 43 pages), DOCX, XLSX and ZIP are read; scanned pages go through OCR (RapidOCR installed and measured here; French accents are lost, so a DIRECT never rests on OCR); legacy `.doc` / `.xls`, encrypted, corrupt, oversize and zip-bomb files fail with a reason and keep the original. Originals are stored content-addressed and checksum-verified on read. | **[V]** `test_documents_robots_parse.py` (26), `test_prepare.py` |
| Missing documents go to the human queue | A listed document that is blocked, fails, is unsupported, or is an unread archive member, or a notice with no documents at all, keeps the tender closed and leaves one queue item with the reason. A person can upload the document instead. | **[V]** `test_every_way_the_path_stays_closed_leaves_a_queue_item`, `test_an_upload_stands_in_...` |
| Only DIRECT reaches the autonomous path | Eligible = DIRECT, every document read, not French-only, an ordinary RFP, in scope. Enforced in the repo, the driver predicate (re-checked every time), the API (409 with the reason) and a database trigger. An amendment makes the classification stale and stops the bid. | **[V]** `test_a_direct_tender_with_every_document_read_is_eligible_and_only_then`, `test_the_driver_re_checks_...`, `test_the_database_refuses_autodrive_...` |
| Rules first, LLM second | The model runs only when the rules found no statement at all, is off by default, has no tools, can never answer DIRECT, and its quotation must appear verbatim in the tender. Not run against a real model. | **[V]** with a scripted model, `test_classification_llm.py` (17); **[U]** real model |
| Real feed, end to end | All 925 notices applied to a real PostgreSQL (774 bids), then the 725 still open prepared offline in 10 s: 0 documents requested (robots.txt blocks them), 2 robots.txt requests, 383 UNKNOWN / 300 ARIBA / 35 OTHER / 7 CONNECT_BRU, **0 eligible**, 725 queue items, audit chain intact. | **[V]** one-off script (not committed) |
| Full suite | **673 passed, 0 failed** in one process against real PostgreSQL (378 s), up from 516 (+157). `ruff check .` and `ruff format --check .` clean (168 files). | **[V]** |
| The tests have teeth | Eleven protections broken one at a time (OCR deciding DIRECT, the negated-Ariba block, robots.txt, eligibility ignoring blockers, the driver's re-check, model-quote verification, store checksums, archive members, closing only the system's own queue items, longest-robots-rule, refusing autodrive). **One survived** (the negated-Ariba block was masked by other conflicts); a test isolating it was added and it is now caught. | **[V]** script not committed |

### What changed

* **Migration 014**: `tender_documents` (every attachment and archive member, with its status and why),
  `tender_preparations`, append-only `classifications` (label, method, rationale, verbatim evidence,
  conflicts, blockers, eligibility) with CHECK constraints, a `current_classifications` view, and the
  autodrive trigger; `document` and `classification` audit event types.
* **`govbid/documents/`**: `robots.py` (RFC 9309 matcher), `fetch.py` (two fixed hosts, robots honoured,
  third parties never fetched), `storage.py`, `parse.py`, `ocr.py`, `language.py`, `service.py`,
  `prepare.py`, CLI `python -m govbid.documents prepare|status`.
* **`govbid/classification/`**: `rules.py` (evidence extraction and the decision table), `llm.py`,
  `service.py` (decide, store, sync the human queue), `handoff.py`, `report.py`.
* **API**: documents list/detail/download/upload, prepare, preparation status, classification (history and
  a person's decision), hand-off package as JSON or Markdown; autodrive refused with the reason.
* **Scheduler**: `prepare_tenders` (off unless `PREPARE_ENABLED`; stops on the kill switch).
* STATUS_REPORT section 6 item 19 (whole PDF as base64 in a prompt) moves to fixed: the agent refuses a real
  tender PDF and documents are read by the deterministic reader. Manual and WhatsApp uploads now keep
  the original as a tender document and are classified too.
* Existing tests changed only to start from an eligible bid where they test driving machinery
  (`make_eligible`), and the migration test's table list.

### Deferred / not verified

* **[U] Real downloads.** Nothing is fetched automatically from either host because both robots.txt files
  disallow it (OPEN_QUESTIONS 36). The fetch path is tested against recorded bytes through a stand-in for the
  host; it has never downloaded a document inside the product.
* **[U] Real model**, **[U]** GitHub Actions, Python 3.12, Docker (unchanged).
* **[R]** Two-column bilingual PDF forms can interleave; the rules then say UNKNOWN (safe).
* **[R]** Labels are one reader's; the holdout is small. Object storage, legacy Office formats, an owner
  interest filter and the queue UI are not built (OPEN_QUESTIONS 38, 40, 41; Phases 5 and 9).

### Owner actions for Phase 4

1. **Read OPEN_QUESTIONS 36 (robots.txt)** and decide: legal review (W25), whether feed and document
   downloads are acceptable, whether to ask CanadaBuys for a sanctioned route. Nothing downloads
   until you set `DOCUMENT_FETCH_IGNORE_ROBOTS=true`.
2. Confirm 37 (what DIRECT means; only ordinary RFPs eligible) and tell me which departments or
   categories you want to see (38: hundreds of queue items otherwise).
3. Spot-check a dozen labels (42) and send tenders whose real submission method you know.
4. Pick object storage and residency (40) before production.

## Phase 3: Ingestion (W5)

Branch `phase-3-ingestion` (on top of `phase-2-orchestrator`; nothing pushed or merged). Exit
criterion from the brief: *runs against recorded real feed files.*

### Exit criteria and evidence

| Criterion | Result | How verified |
|---|---|---|
| Runs against recorded real feed files | The official CanadaBuys open-data files, recorded as fixtures: **82 real open notices** (chosen to cover every source prefix, notice type, category mix and amendment number, plus the awkward ones: empty description, HTML entities, the longest text, a non-ASCII solicitation number, several attachment URLs), the real "new notices" file, and **20 real Cancelled/Expired notices**. Rows are byte-for-byte what the feed published (`MANIFEST.json` has source URLs and checksums; `scripts/build_feed_fixtures.py` rebuilds them). | **[V]** `test_ingest_feed.py`, `test_ingest_fetch.py`, `test_ingest_sync.py`, `test_ingest_api.py`; the whole path runs on a real PostgreSQL, only the HTTP boundary is replaced by a host that serves the recorded bytes with real ETag / Content-Length / Content-MD5 behaviour |
| ...and against the live feed | The **entire real open-tender file (925 notices) was applied to a real database**: 925 tenders, 925 versions, 774 bids, 151 construction-only notices kept without bids, 0 rejected rows. A second run fetched the feed **live through the real HTTP client**, verified it and found it byte-identical (sha256) to the saved copy, so it stopped as `unchanged` after one request. | **[V]** one-off run (throwaway script, not committed), embedded PostgreSQL 16 + the real network |
| One row per tender (dedupe) | Keyed by CanadaBuys `referenceNumber`; a unique index enforces it. Re-reading the same bytes costs one conditional request; a re-ordered copy of the same notices adds nothing. | **[V]** `test_reading_the_same_file_again_is_a_cheap_no_op`, `test_the_same_notices_in_a_different_file_are_not_duplicated`, `test_the_database_itself_refuses_a_second_row_for_one_reference` |
| Amendments and closing-date changes | A changed notice gets a new immutable version and an `amended` event listing which fields moved; a moved closing time also gets `closing_date_changed` with direction and hours. An older amendment number never overwrites a newer one. | **[V]** `test_an_amendment_makes_a_new_version_...`, `test_a_closing_date_moved_earlier_...`, `test_an_older_amendment_never_overwrites_...` |
| Cancellations | A tender that leaves the open snapshot is `missing`; the per-fiscal-year status files say Cancelled/Expired and the tender is cancelled/closed with the timestamp; past its closing time it is closed without any lookup; unexplained ones are flagged. | **[V]** `test_a_tender_that_vanishes_and_is_cancelled_...`, `test_an_expired_status_closes_the_tender`, `test_a_vanished_tender_whose_closing_time_passed_...`, `test_a_tender_that_vanishes_unexplained_...` |
| A change under a bid already moving stops it | Amended, cancelled, closed, reopened or unexplained-missing tender plus a bid past `discovered` (or opted in, or waiting on an approval or job): autodrive is switched **off** and an escalation is opened (audited, never duplicated). A bid nobody started is just updated. A cancelled, closed or past-deadline tender is never driven, whatever else is true. | **[V]** `test_amending_a_tender_under_an_in_flight_bid_...`, `test_a_cancelled_closed_or_past_tender_is_never_driven` |
| Fails closed | A damaged, truncated, wrong-format or suspicious file changes nothing: bad structure, non-UTF-8, missing column, a download that fails its Content-Length/MD5, a snapshot far smaller than the last, too many rejected rows, an unreachable host, and a database error half way through (the whole feed rolls back). One bad row is skipped with its reason recorded. | **[V]** `test_a_snapshot_far_smaller_...`, `test_a_file_with_many_bad_rows_...`, `test_a_failure_while_applying_rolls_the_whole_feed_back`, and the parser and fetcher files |
| Polite, one host | Fixed official https host only (redirects too); identifying User-Agent; 5 s between requests; conditional requests; retry with back-off honouring `Retry-After`; size cap. The test suite cannot reach the real network (an autouse guard). | **[V]** `test_ingest_fetch.py`, `test_the_suite_cannot_reach_the_real_network` |
| The tests have teeth | Eight protections were broken one at a time (stale amendments, the in-flight stop, the shrunken-snapshot check, the closing-time offset, the MD5 check, the host allow-list, the never-drive-a-cancelled-tender guard, apply atomicity) and a test failed each time. (My first atomicity mutation did not actually change behaviour and "survived"; it was redone correctly and is caught.) | **[V]** mutation run, every file restored; the script is not committed |
| Full suite | **516 passed, 0 failed, 0 xfailed** in one process against real PostgreSQL (312 s), up from 414 (+102: 36 parser, 19 fetcher, 28 sync, 19 API/scheduler/guards). `ruff check .` and `ruff format --check .` clean (141 files). No existing test was changed except two additive edits: the migration test now also expects the four new tables, and section 6 item 17 moved from deferred to fixed. | **[V]** |

### What changed

* **Migration 013**: feed facts on `rfps` (reference number, amendment, notice type, procurement
  method, categories, scope, notice URL, attachment URLs, content hash, feed state, first/last seen,
  closed/cancelled times); `feed_runs` (one row per fetch, at most one running per feed),
  `feed_rejects`, `tender_versions` and `tender_events` (append-only; the database refuses updates).
* **`govbid/ingestion/`**: `feed.py` (strict parser: structure errors refuse the file, row errors
  reject the row; text cleaned, never interpreted; closing times in the feed's fixed UTC-05:00),
  `fetch.py` (polite verified downloader), `sync.py` (one transaction per feed; the rules above),
  `runner.py`, CLI `python -m govbid.ingestion run|status`.
* **API** (behind the session): `GET /api/ingestion/runs[/{id}]`, `POST /api/ingestion/runs`
  (background, one at a time), `GET /api/tenders` (filter by scope, status, text),
  `GET /api/tenders/{id}/history` (every version and event).
* **Scheduler**: `ingest_open_tenders` every `INGEST_INTERVAL_MINUTES` when `INGEST_ENABLED`
  (default off); stops on the kill switch. The legacy awards-page scrapers now need
  `AWARDS_SCRAPE_ENABLED` (default off).
* **Driving guard**: the driver predicate, the engine and the API all refuse to work on a
  cancelled, closed or past-deadline tender.
* STATUS_REPORT section 6 item 17 (wrong scrape target) moves from deferred to fixed, with named
  evidence tests in `test_section6_traceability.py`.

### Deferred / not verified

* **[U]** No *real* amendment, closing-date move or cancellation of a tender we had seen open has
  been observed yet: the live feed had not republished between my two fetches. Those tests use real
  rows with named columns edited (the edits are visible in the tests); the real files prove the
  parsing and the first-load and dedupe path. Run `python -m govbid.ingestion run` against the live
  feed over a few days to watch real changes.
* **[U]** The 26 MB per-fiscal-year status file was exercised through recorded rows, not downloaded
  live inside the sync path (I downloaded it once to build fixtures).
* **[U]** GitHub Actions, Python 3.12, Docker (unchanged from earlier phases).
* **[R]** Applying a feed runs row by row inside one transaction; later hourly runs write only
  changed rows, but the first 925-row load is 925 inserts and was not timed against a remote
  database.
* Attachments are listed, not downloaded; the notice's third-party portal links are stored but not
  yet classified (Phase 4).
* An amendment does not yet invalidate approvals already given (OPEN_QUESTIONS 31); that needs
  requirements and drafts (Phases 5-6).

### Owner actions for Phase 3

1. Put a contact address or URL in `INGEST_USER_AGENT`, then set `INGEST_ENABLED=true` (with
   `SCHEDULER_ENABLED=true`) when you want hourly ingestion; or run `python -m govbid.ingestion run`.
2. Read OPEN_QUESTIONS 27-35. Most useful from you: which supply arrangements / standing offers the
   company holds, and whether RFIs and ACANs should be hidden outright.
3. W25 (legal review of automated access and bid-document terms) is still yours.

## Phase 2: Orchestrator (W15)

Branch `phase-2-orchestrator` (on top of `phase-1-safety-core`; nothing pushed or merged). Exit
criterion from the brief: *a fixture bid moves through every stage unattended in dry-run,
survives a restart mid-run, and cannot skip a gate.*

### Exit criteria and evidence

| Criterion | Result | How verified |
|---|---|---|
| A fixture bid moves through every stage unattended, in dry-run | `discovered -> qualified -> decomposition -> drafting -> review -> ready`. The operator opts the bid in once and decides three gates; the system runs every agent between them by itself, each exactly once. `ready -> submitted` is Phase 7 and remains unreachable (the database refuses it). | **[V]** `test_a_bid_runs_every_stage_unattended_and_stops_only_at_human_gates` (real agents, tools, queue, worker, orchestrator, database; only the LLM is scripted). Checks the 5 stage changes in the audit log, 6 ledger rows, 3 approvals all decided by the human, `dry_run` still on, audit chain intact. |
| Survives a restart mid-run | A process killed inside the 2nd of 3 agents of a stage: a brand-new worker does not touch the job while its lease lives, recovers it when the lease expires, does NOT repeat the finished agent, and finishes the stage. Also: a kill between a human decision and its application; graceful shutdown (no attempt lost); a stalled worker that lost its lease cannot run another agent or move the stage. | **[V]** `test_a_process_kill_mid_stage_is_recovered_without_repeating_finished_steps`, `test_a_kill_between_the_decision_and_its_effect_loses_nothing`, `test_a_worker_shut_down_gracefully_...`, `test_a_stalled_worker_that_lost_its_lease_cannot_move_the_bid`. "Restart" = a new `Worker` + new `BidOrchestrator` sharing only the database. **[U]** not a real OS-level kill of a real process. |
| Cannot skip a gate | The driver stops at every gate however it is run and however often; a decision on a changed artifact does not advance and asks again; a rejection returns the bid with feedback and the agents re-run with it; a rejection in place switches unattended driving off. The Phase 1 database trigger still refuses every other route. | **[V]** `test_the_driver_cannot_pass_a_gate_however_often_it_runs`, `test_a_gate_decided_on_a_changed_artifact_...`, `test_a_rejection_returns_the_bid_and_the_agents_rerun_...`, `test_rejecting_qualification_stops_unattended_driving_...`, plus the Phase 1 trigger tests. |
| The tests have teeth | Five behaviours were broken one at a time (ledger reuse, lease fencing, the engine's lease re-check, the `autodrive` stop, the stale-approval new visit) and the matching test failed each time. | **[V]** mutation run, then every file restored (the throwaway script is not committed). |

### What changed

* **Durable job queue** (`jobs`, migration 012; `orchestrator/queue.py`). One active job per
  (bid, kind) is enforced by a unique index, so enqueueing is idempotent. Workers claim with
  `FOR UPDATE SKIP LOCKED` under a lease with a heartbeat; a worker that dies loses it and the job
  is retried. A crash counts as an attempt, so a job that keeps killing its worker is failed after
  `JOB_MAX_ATTEMPTS` and escalated. Every completion is fenced by the lease holder: a worker that
  lost its lease cannot finish, retry or fail the job. Every lifecycle change is audited in the
  same transaction.
* **Idempotent steps** (`bid_steps`; `repo/steps.py`). Each finished agent step is recorded per
  *stage visit* (`bid_state.stage_seq`, bumped by a trigger on every stage change and by an
  in-place rejection or stale approval). A retried run reuses finished steps (no repeat, no
  re-billing) and re-runs everything on a new visit, so reviewer feedback is always seen.
* **Engine rewrite** (`engine.py`): `run_stage` returns a typed outcome (advanced, awaiting
  approval, idle, stale, halted, retry, failed). The kill switch and spent budgets are *halted*,
  not *failed*: the job is put back without consuming an attempt and nothing is escalated. A step
  failure is retried with exponential backoff, then the bid is escalated. A missing agent is
  escalated at once. `process_bid` / `advance_bid` keep their `AgentResult` contract as wrappers.
* **Automatic stage driving** (`driver.py`, `worker.py`). One predicate says when a bid is drivable
  (opted in, no open escalation, not waiting on a gate, stage has a transition). The next run is
  queued in the same transaction that applies an approval, and a level-triggered sweep repairs
  anything a crash lost. The worker also applies decided approvals and reaps dead leases. Run it
  with `python -m govbid.orchestrator.worker` (or `WORKER_ENABLED=true` in the API); any number of
  workers is safe. A `worker` service is in `docker-compose.yml`.
* **Opt-in per bid** (`bid_state.autodrive`, default **off**). Nothing is driven unasked.
  Switching it off stops a system-queued job before its next agent and before any gate or stage
  change. (An automated security review of the first commit found this was not enforced; fixed
  and tested.)
* **Escalations** (`escalations`, `repo/escalations.py`): the human queue for work the system will
  not continue. A bid with an open escalation is never driven; resolving one is a human act with
  who and why, audited. Phase 4 reuses this table for classification and missing documents.
* **API**: `POST /bids/{id}/advance` now **queues** one run (202, idempotent) instead of running
  an LLM inside the request; `PUT /bids/{id}/autodrive`; `GET /jobs`, `/jobs/{id}`,
  `POST /jobs/{id}/cancel`; `GET /escalations`, `POST /escalations/{id}/resolve`. All behind the
  session requirement; starting work is refused (503) while the kill switch is on.
* The scheduler no longer applies approvals (the worker does); `check_approvals` is gone.

### Deferred / not verified

* **[U]** No real LLM, GitHub Actions run, Python 3.12, or Docker (including the new compose
  `worker` service). No OS-level process kill: the restart tests simulate it with an exception no
  handler catches, which leaves exactly the state a SIGKILL would (a running job holding a lease).
* **[R]** At-least-once, not exactly-once: if an agent finishes but its ledger row cannot be
  written, the step runs again. The agents' write tools replace rather than append, so a repeat is
  safe; an agent that passes `replace=false` could duplicate rows (Phases 5-6 tighten the tools).
* **[R]** A step that is *running* when the operator turns `autodrive` off finishes (its result is
  kept in the ledger and reused if driving resumes) but the stage is not changed.
* **[R]** There is no cap on how many times a human can reject and re-run the same gate; each
  loop needs a human and is bounded by the per-bid token budget (OPEN_QUESTIONS 24).
* Driving does not yet consult classification or the bid-value cap. Once classification exists
  (Phase 4) only DIRECT bids may be driven unattended; the value cap applies to the submission
  adapters (Phase 7). Until then the per-bid opt-in is the control.

### Verification run

Run locally against the embedded PostgreSQL 16 + pgvector (the same fixtures CI uses), **[V]**:

| Step | Result |
|---|---|
| `ruff check .` | All checks passed |
| `ruff format --check .` | 128 files already formatted |
| `test_migrations.py`, `test_hygiene.py`, `test_section6_traceability.py` | 31 passed (migration 012 applies on a fresh database; env vars and `.env.example` agree) |
| `pytest -q` (one process) | **414 passed, 0 failed, 0 xfailed** (311 s) |

Growth since Phase 1: 378 -> 414 (+17 queue tests, +19 pipeline tests). Three `test_api.py` tests
were rewritten for the queued `/advance` contract (each keeps the property it protected: refused
at `ready`, fail-closed without an LLM, stops at a pending approval); no test was deleted, skipped
or weakened. Not run here: GitHub Actions, Python 3.12, Docker.

### Owner actions for Phase 2

1. Decide how the worker runs in production (its own process is recommended, or `WORKER_ENABLED`).
2. Read OPEN_QUESTIONS 22-26 and confirm or change the defaults chosen (opt-in per bid, what a
   rejection does, retry limits).
3. Opt a bid in with `PUT /api/bids/{id}/autodrive {"enabled": true}` only when you want it
   driven; keep dry-run on and the budgets set.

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
