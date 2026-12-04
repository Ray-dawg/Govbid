# PLATFORM OPERATOR CHECKLIST

What the **platform operator** (the owner of the service, not a business using it) must decide, supply or check
before the service holds a real business's data. It replaces the platform half of `DEFERRED_TO_DEPLOYMENT.md`; the
other half, for each business, is `TENANT_ONBOARDING_CHECKLIST.md`.

Numbers like (Q36) point to `OPEN_QUESTIONS.md`, which has the reasoning and marks each item PLATFORM, TENANT or
OBSOLETE. Nothing here blocks development. Until each item is settled the **conservative default in the right-hand
column is what the system does**, and that always means it does less: nothing spends, nothing sends, nothing is
asserted, a person decides.

Work top to bottom. Part 1 must be done before anything real happens. Part 9 is the order for the first supervised
live run.

---

## Part 1. Before the service can run for anyone

| # | What | Default until done |
|---|---|---|
| 1.1 | **Database.** Provision PostgreSQL 16 with `pgvector`; pick host and region (Q5, Q8); confirm backups exist and a restore has been tried. Migrations are forward-only: recovery is "restore, then ship a new migration" | Local embedded Postgres only |
| 1.2 | **Two database roles.** The table owner runs migrations (`DATABASE_MIGRATION_URL`). The application connects as the unprivileged role (`govbid_app`: not a superuser, `NOBYPASSRLS`, owns nothing) through `DATABASE_URL`. Give `govbid_app` its own password. The API and the worker refuse to start as any role that row-level security does not bind, and `DB_ALLOW_PRIVILEGED_ROLE` is refused in production | The app will not start |
| 1.3 | `CREDENTIAL_ENCRYPTION_KEY`: a Fernet key that encrypts every business's mailbox password. Keep it in a secrets store and back it up separately from the database: losing it makes every stored mailbox password unreadable (a business must re-enter it); rotating it needs a re-encrypt that does not exist yet | A password cannot be stored |
| 1.4 | `LLM_MODEL` and the platform's `ANTHROPIC_API_KEY` (one key for all businesses, usage metered per business; Q2, Q104); embeddings: `EMBEDDING_PROVIDER` / `EMBEDDING_MODEL` and its key | Every agent refuses to run |
| 1.5 | `LLM_INPUT_USD_PER_MTOK` / `LLM_OUTPUT_USD_PER_MTOK` (copy from the provider's price list) if any business will use a spend budget (Q11) | A spend budget refuses to run |
| 1.6 | **Platform budget ceiling** (`platform_controls`): raise the daily token and spend ceilings from **0**. Every model call must pass the business's own budget and this ceiling (Q103) | No business can spend |
| 1.7 | Web and API: HTTPS in front of both; `SESSION_COOKIE_SECURE=true` (the default); `API_BASE_URL` for the web app; explicit `CORS_ORIGINS`; `TRUSTED_PROXY_HOPS` = the number of proxies **in front of the web app that each append the connecting address** to `X-Forwarded-For` (one edge proxy: 1; none: 0). The web app's own server passes the header through and adds nothing, so it is not counted, and with a number too high a client can choose its own rate-limit address (measured on the images, Q119); check it by signing in through the real address with a made-up header and reading the address in the audit log; a shared rate-limit store (Q16, Q87) | Plain-http local only |
| 1.8 | Run the worker as its **own process**: `python -m govbid.orchestrator.worker`. One worker serves every business. With none running nothing is driven, watched or alerted (Q25, Q81) | Nothing is driven |
| 1.9 | Create platform staff accounts: `python -m govbid.tenancy create-staff --email you@example.com`. Staff sign in at `/platform` with their own sessions and cannot sign in to a business | No staff, no admin area |
| 1.10 | Never run `scripts/dev_stack.py` or `scripts/e2e_stack.py` in or near production (they print a public password and seed demo data) (Q89) | Refuse if `DATABASE_URL` is set |
| 1.11 | **Metrics and alerts (Q114).** Set `METRICS_TOKEN` (a long random secret), point a Prometheus at `/api/metrics` with it as a bearer credential, load `ops/alerts.yml`, and route the alerts to a person who will see them (an alert manager, a pager, an email). Without a token nothing is served; without a scraper nothing is watched | No metrics, no alerts |
| 1.12 | **GitHub settings that enforce the pipeline (Q116).** Branch protection on `main` requiring the check **CI gate** (and requiring branches to be up to date, and no direct pushes); create the `staging` and `production` environments, give each its own `RAILWAY_TOKEN` and `DATABASE_MIGRATION_URL`, set each environment's **deployment branches to `main` only** (the workflow also refuses production from any other branch), and require a reviewer for `production`. Check the Railway service names in `deploy.yml` (`govbid-api`, `govbid-api-staging`) are yours. **The deploy workflow deploys only the API** (not the web app or the worker) and assumes Railway's behaviour for ports, volumes and health checks: the exact list of what it needs is `PRODUCTION_READINESS.md`, Part 3.2, and `OPEN_QUESTIONS.md` 119. None of this can be set from a file | Nothing is enforced |
| 1.13 | **Backups (Q110, Q112).** Back up the whole database and the document store on a schedule with `python -m govbid.ops.backup backup --out <dir>` (needs `pg_dump`; set `PG_BIN_DIR` if it is not on the PATH; **set `BACKUP_SIGNING_KEY` and keep it off the backup store**, or the backups are unsigned and a restore refuses them), copy them off the host, and **prove they restore**: `python -m govbid.ops.backup verify --backup <dir>` restores into a scratch database and checks every business against its fingerprint. Rotate backups out no later than your deletion promise (3.4). Keep the encryption key (1.3) apart from the backups | No backups |
| 1.14 | **Second factor (Q117).** Every platform staff member, every business owner and everyone holding the release permission must sign in with a password **and** a code from an authenticator app. Nothing to configure except that `CREDENTIAL_ENCRYPTION_KEY` (1.3) **must be set**: it seals the secrets, and without it these people cannot sign in at all (the health check reports `credential_key_configured`). `APP_ENV=production` refuses `MFA_ALLOW_UNENROLLED`. A new person's first sign-in sets theirs up; hand them their temporary password by a channel other than a shared mailbox, because **until they finish setting up, the password is all that protects the account**. Staff: ask each person to sign in at `/platform` and finish setup before you rely on the account | Nobody who must have one can get in without one |
| 1.15 | **Someone lost their authenticator.** In order: (1) a recovery code (ten, shown once at setup); (2) another owner of the same business resets it (Settings, Team, audited); (3) **you**, at the deployment's command line, only after confirming who they are some other way (a call back to a number you already held): `python -m govbid.auth reset-mfa --email them@example.com --by "Your Name" --reason "..." --confirmed-identity "called back on the number on file"` (add `--staff` for a staff member). It removes the factor, signs them out everywhere, leaves their password alone and writes to the audit logs; they set up a new one at their next sign-in. **Platform support cannot do any of this and a support grant never can** (Q117) | A person who lost both is locked out until you do (3) |
| 1.16 | **Run it from the images** (`docker-compose.yml`, Q119): `CREDENTIAL_ENCRYPTION_KEY=... docker compose up --build --wait`, then `python scripts/e2e_images.py` runs the whole browser suite against it. That stack is for a laptop or CI: it has throwaway database passwords, plain http and a database on this machine's loopback only. A real deployment sets each of those from its own secrets store | Not run in production |

## Part 2. Upgrading a database that held the single operator's data (migration 019)

1. Take a backup and **restore it somewhere to test first**. Migration 019 turns the existing data into tenant number one
   (Q105). It was tested here on a hand-built legacy database and on the local development database; it was **not**
   tested on a copy of a real populated database (`[U]`).
2. Stop the API and the worker. Run `python -m govbid.db.migrate up` as the table owner.
3. Check tenant one: its name (taken from its verified `legal_name` fact when there is one), its owner account, and that its
   controls (kill switch, dry-run, budgets, cap, channels) carried over unchanged.
4. **Move the stored documents (Q102). Not needed if production starts from a fresh database, which is the plan.**
   If you do upgrade a database that already holds documents: originals now live under `shared/ab/cd/<sha>` (public
   tender documents) and `tenants/<tenant one id>/ab/cd/<sha>` (uploads, packages, evidence) inside `DOCUMENT_STORE_DIR`.
   The migration changes database rows, not files, and **nothing moves the old flat files**: until you do, a document
   read fails closed ("stored document is missing") and the tender goes to a person. This move is not scripted.
5. Re-enter the mailbox password for tenant one (the old environment SMTP settings are no longer read; a business's
   mailbox is its own channel) and re-list its WhatsApp numbers if used (platform staff must verify them again, Q98).
6. Start the API, then the worker. Check `GET /api/health`, sign in as tenant one's owner, and look at the audit log.

## Part 3. Legal and policy decisions (yours; a business cannot make these)

| # | Decision | Default until decided |
|---|---|---|
| 3.1 | **robots.txt (Q36). Read this one.** Both tender-document hosts tell generic clients `Disallow: /`. Is automatic fetching of (a) the open-data feed files and (b) tender documents acceptable? Do you want to ask CanadaBuys for a sanctioned route? Legal review of automated access and terms (W25) | Feed ingestion is allowed once switched on; **document downloads are blocked** and every tender goes to a person until documents are uploaded or `DOCUMENT_FETCH_IGNORE_ROBOTS` is set |
| 3.2 | Data residency (Q8, Q40): tender and company text goes to the model and embedding providers, and documents sit on your storage. Which providers and regions; may documents leave Canada. Decide what to tell each business (the onboarding checklist asks them to acknowledge it) | Nothing is sent anywhere |
| 3.3 | **Same-tender overlap and unattended release (Q95). DECIDED:** unattended release is off platform-wide (`platform_controls`, off by default), so every bid is released by a person and a business learns nothing about any other. Do not turn it on before taking legal advice and deciding what a business is told when two of them bid on one tender | Off |
| 3.4 | **Closing a business and deleting its data (Q19, Q97). Built.** Closing ends access and starts a retention clock (**30 days by default; a platform setting**, fixed per business when it is closed); deletion is then permanent (rows, embeddings, files) and leaves only a record of counts. **Confirm the 30 days with your lawyer and your contract, and make backup retention (1.13) no longer than that** (Q112). Closing needs the name of who confirmed the business has taken its export (it cannot sign in afterwards) | 30 days; backups are not touched by a deletion |
| 3.5 | Suspension (Q96): what its users are told, how long it may last, who reinstates | Users get "This business is not active (suspended or closed)"; data is kept; a suspended business gives staff no support access |
| 3.6 | Support access (Q106). **DECIDED:** owner-granted, read-only, 72 hours at most (the database refuses more), revocable at any time, every view in both audit logs. Whether a second staff approval is needed is still yours | One staff member, 72 hours, audited in both logs |
| 3.7 | WhatsApp (Q7, Q98). **DECIDED:** off for every business (`platform_controls.whatsapp_enabled`); alerts go by email and the inbox. Turning it on later also needs `WHATSAPP_APP_SECRET`, `WHATSAPP_VERIFY_TOKEN` and a way for staff to verify each number | Off |
| 3.8 | Identity (Q99, Q107): one email address belongs to one business; no forced password change; no multi-factor sign-in. Accept, or build before launch | Strength checked when a password is set |
| 3.9 | Roles (Q108). **DECIDED:** owner, approver, viewer; the final send gate needs the owner or an approver the owner named (`may release`); no approver starts with it; any approver may still reject | As built |
| 3.10 | One shared platform model key versus a key per business (Q104) | One shared key, usage metered per business |
| 3.11 | Is "isolation by row-level security and a per-transaction setting" enough, or do you want a database per business (Q100, Q101)? Phase 10 added checks that no outside text becomes SQL, which is strong evidence and not a proof | Row-level security |
| 3.12 | A second person to verify certifications or high-value facts (Q59); malware scanning of uploaded forms (Q70) | Owner-only verification, no scan |
| 3.13 | Hard stops: `BID_MIN_HOURS_TO_CLOSE` (72, the floor a business may raise but not lower), the security-requirement exclusion, whether any override should ever exist (Q45, Q51) | 72 h; security-gated tenders excluded; no override |
| 3.14 | DIRECT definition ("one stated email address") and whether "email A and B" is correctly sent to a person (Q37) | As written |
| 3.15 | Delete: the legacy awards scrapers (Q35), the old benchmark pricing library (Q56), the old Word/Excel `assembly_service` (Q64), the "Myra AI" sample fixtures (Q9) | Present but unreachable |
| 3.16 | Lockout after 5 bad passwords can be used against a person (Q15); rate limits per process (Q16) | 5 failures / 15 minutes |
| 3.17 | Merge duplicate tenders by solicitation number (Q32)? Should the platform kill switch block manual ingestion runs too (Q30)? | Not merged; manual runs still work |

## Part 4. Shared pipeline (no business involved)

| # | What | Default |
|---|---|---|
| 4.1 | A real contact in `INGEST_USER_AGENT` (Q29), then `INGEST_ENABLED=true` | Off |
| 4.2 | `PREPARE_ENABLED` (download, parse, classify) only after 3.1 is decided | Off |
| 4.3 | Document storage: object storage in place of local disk (replace `govbid/documents/storage.py` behind `put`, `get`, `exists`), OCR as a service or in-process (Q39, Q40) | Local disk, content-addressed, kept apart per business |
| 4.4 | `CLASSIFY_LLM_ENABLED`, `REQUIREMENTS_LLM_ENABLED` (model second stages) only after a supervised real-model pass (Q43, Q48) | Off |
| 4.5 | Spot-check about a dozen of the 85 hand-labelled tenders and send any whose true submission method you know (Q42) | Labels are one reader's |
| 4.6 | `AWARDS_SCRAPE_ENABLED` only after the scraper has been checked against the live site (Q35, Q77) | Off |

## Part 5. Platform controls

* **Platform kill switch** (`platform_controls.kill_switch`): stops every business's jobs and sends and ingestion at once. It overrides every business's own.
* **Platform budget ceiling** (1.6) overrides every business's budget.
* A business's own kill switch, **suspension** and the platform switch together decide whether it can run (effective kill = any of the three). Check them in `/platform`.
* Every platform action is written to the platform audit log; every use of a support grant is written to both logs.

## Part 6. Audit and backups

* The audit logs are tamper-evident (hash chain per business; `audit_log_verify`), not tamper-proof. Copy them off the host and decide retention (Q19, 3.4).
* Take database backups (1.13); keep the encryption key separately (1.3). **To bring one business back:** `python -m govbid.ops.backup restore-tenant --backup <dir> --slug <slug> --by <you> --reactivate-owner <email> --owner-password-stdin` (the new password is read from standard input). It refuses if the business still has data, verifies the result against the backup or changes nothing, and **never brings back access or in-flight work**: no sessions or grants; every user deactivated with no usable password but the one owner you name, who gets the NEW password you supply (confirm who they are by another route first); the business comes back with its **kill switch ON, dry-run ON, channels disabled, jobs cancelled and WhatsApp numbers un-verified**, and an item for a person on every bid whose send was approved but is not shown sent: **look in the sending mailbox before releasing any of them again** (Q110).
* The daily jobs (scheduler, so `SCHEDULER_ENABLED=true`): verify every audit chain (alert `AuditChainBroken`) and delete closed businesses whose retention has ended. Run the API with the scheduler in exactly one place.
* Dependency, secret and static analysis in CI (ruff's security rules are on). **CI has never run** (GitHub Actions, Python 3.12, Docker); all results so far are local on Python 3.11 with an embedded PostgreSQL.

## Part 7. Things that could not be verified here (`[U]`): do these on the real systems

* [ ] A **supervised real-model pass** on a non-sensitive tender, reading the audit log (Q21, Q43, Q48, Q58, Q79). Nothing model-facing has run against a real model.
* [ ] **A real send** to your own mailbox with dry-run off, one bid, watched, from a test business (Q71). Real providers differ on authentication, size limits, DKIM and rate limits; check the 10 MB limit (Q66).
* [ ] **A real alert** (`POST /api/notifications/test`) and, if used, a real WhatsApp message (Q73, Q82).
* [ ] Migration 019 on a copy of a **real populated** database (Part 2).
* [ ] Isolation checks against your real deployment: sign in as two test businesses and confirm each sees nothing of the other.
* [ ] Screen-reader and cross-browser checks (the browser suite runs Chromium only). OCR and file-type limits on real documents (Q39, Q41).
* [ ] **CI on GitHub** (never run), the Docker images (never built here) and the deploy workflow (never run), with the settings in 1.12.
* [ ] A **restore drill on a real backup** of a real database (1.13), and metrics and alerts reaching a person (1.11).
* [ ] The CanadaBuys feed shape over time (Q28, Q33); closing times use a fixed UTC-05:00 so near a closing hour in summer a bid may be an hour tighter than it looks (Q68).

## Part 8. Creating a business

1. `python -m govbid.tenancy create-tenant --slug my-business --name "My Business Ltd." --owner-email owner@example.com`
   (or use `/platform`). Businesses are created only by platform staff; there is no self-signup. A new business starts with
   **dry-run on, budgets 0, no channels, an empty knowledge base and autodrive off**, and the owner is made first.
2. Hand the owner their temporary password by a channel other than email to a shared address; they will follow
   `TENANT_ONBOARDING_CHECKLIST.md`.
3. WhatsApp is off for every business (3.7). If you ever turn it on and a business asks for numbers, **verify each** before it routes anywhere (Q98), after checking the person really controls it.
4. A business's budgets stay 0 until its owner sets them *and* the platform ceiling (1.6) allows it.

## Part 9. First supervised live run: the order I recommend

1. Deploy with the **platform kill switch available, ceilings small, dry-run on for every business**. Create staff. Confirm login and the empty states.
2. Set `LLM_MODEL`, the key and tiny budgets. Run **one** non-sensitive tender through classification and requirements for **one test business**. Read its audit log.
3. Create a **second test business** and run the same tender through both. Confirm each sees nothing of the other and that the overlap rule holds both for a person.
4. Enter and verify facts and rates for a test business (see its onboarding checklist). Run one draft; read what the writer did.
5. Turn on ingestion with a real `INGEST_USER_AGENT`; leave preparation off (or upload documents) until 3.1 is decided.
6. Send a test alert in dry-run, then live to yourself.
7. Configure a test business's bid mailbox to **your own mailbox**, take one bid through the final gate with dry-run off, check what arrived.
8. Suspend the test business and the platform switch in turn and confirm in-flight work stops.
9. Only then onboard a real business, and consider unattended release (a per-business decision) only after a real send has been seen working.

---

## Decisions made in earlier phases that you may want to revisit

| # | Decision | Default |
|---|---|---|
| 9.1 | Anything removed from the prototype you want back: win score, drag between stages, Analytics / Contracts pages, AI-strategy toggles, email digest (Q86) | Removed: nothing behind them |
| 9.2 | Nonce-based CSP (Q88) and the end-to-end suite (Q91): **built in Phase 10.** Screen-reader and cross-browser checks are not | Chromium only |
| 9.3 | Will people use it on a phone (Q90)? | Desktop layout with a simple menu |
| 9.4 | Saving a draft section has no version check, so a second tab or job can overwrite it (Q92) | Screen warns, cannot prevent |
