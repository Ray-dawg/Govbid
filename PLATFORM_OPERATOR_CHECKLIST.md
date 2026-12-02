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
| 1.7 | Web and API: HTTPS in front of both; `SESSION_COOKIE_SECURE=true` (the default); `API_BASE_URL` for the web app; explicit `CORS_ORIGINS`; `TRUSTED_PROXY_HOPS` = number of proxies in front of the API; a shared rate-limit store (Q16, Q87) | Plain-http local only |
| 1.8 | Run the worker as its **own process**: `python -m govbid.orchestrator.worker`. One worker serves every business. With none running nothing is driven, watched or alerted (Q25, Q81) | Nothing is driven |
| 1.9 | Create platform staff accounts: `python -m govbid.tenancy create-staff --email you@example.com`. Staff sign in at `/platform` with their own sessions and cannot sign in to a business | No staff, no admin area |
| 1.10 | Never run `scripts/dev_stack.py` in or near production (it prints a public password and seeds demo data) (Q89) | Refuses if `DATABASE_URL` is set |

## Part 2. Upgrading a database that held the single operator's data (migration 019)

1. Take a backup and **restore it somewhere to test first**. Migration 019 turns the existing data into tenant number one
   (Q105). It was tested here on a hand-built legacy database and on the local development database; it was **not**
   tested on a copy of a real populated database (`[U]`).
2. Stop the API and the worker. Run `python -m govbid.db.migrate up` as the table owner.
3. Check tenant one: its name (taken from its verified `legal_name` fact when there is one), its owner account, and that its
   controls (kill switch, dry-run, budgets, cap, channels) carried over unchanged.
4. **Move the stored documents (Q102).** Originals now live under `shared/ab/cd/<sha>` (public tender documents) and
   `tenants/<tenant one id>/ab/cd/<sha>` (uploads, packages, evidence) inside `DOCUMENT_STORE_DIR`. The migration changes
   database rows, not files, and **nothing moves the old flat files**: until you do, a document read fails closed ("stored
   document is missing") and the tender goes to a person. The database says which documents are shared and which belong to
   tenant one. This move is not scripted.
5. Re-enter the mailbox password for tenant one (the old environment SMTP settings are no longer read; a business's
   mailbox is its own channel) and re-list its WhatsApp numbers if used (platform staff must verify them again, Q98).
6. Start the API, then the worker. Check `GET /api/health`, sign in as tenant one's owner, and look at the audit log.

## Part 3. Legal and policy decisions (yours; a business cannot make these)

| # | Decision | Default until decided |
|---|---|---|
| 3.1 | **robots.txt (Q36). Read this one.** Both tender-document hosts tell generic clients `Disallow: /`. Is automatic fetching of (a) the open-data feed files and (b) tender documents acceptable? Do you want to ask CanadaBuys for a sanctioned route? Legal review of automated access and terms (W25) | Feed ingestion is allowed once switched on; **document downloads are blocked** and every tender goes to a person until documents are uploaded or `DOCUMENT_FETCH_IGNORE_ROBOTS` is set |
| 3.2 | Data residency (Q8, Q40): tender and company text goes to the model and embedding providers, and documents sit on your storage. Which providers and regions; may documents leave Canada. Decide what to tell each business (the onboarding checklist asks them to acknowledge it) | Nothing is sent anywhere |
| 3.3 | **Same-tender overlap policy (Q95).** When two businesses hold a bid on one solicitation the platform holds both out of the unattended path and tells each only "platform policy: a person releases this bid". That leaks one bit. Accept it, tell both plainly, or let a business opt out? | Both held; one bit leaked |
| 3.4 | **Deletion and retention (Q19, Q97).** Export and suspension exist; **deletion does not**. How long is a business's data and audit log kept after it leaves; may it ask for deletion; what of a bid that has outcomes | Nothing is ever deleted |
| 3.5 | Suspension (Q96): what its users are told, how long it may last, who reinstates | Users get "This business is suspended"; data is kept |
| 3.6 | Support access (Q106): the longest a business may grant (`SUPPORT_GRANT_MAX_HOURS`, 72; the database caps at 7 days) and whether a second staff approval is needed | One staff member, 72 hours, audited in both logs |
| 3.7 | Should the WhatsApp channel exist at all (Q7, Q98)? One Meta app and webhook serves every business | Off: the webhook refuses everything until `WHATSAPP_APP_SECRET` and `WHATSAPP_VERIFY_TOKEN` are set |
| 3.8 | Identity (Q99, Q107): one email address belongs to one business; no forced password change; no multi-factor sign-in. Accept, or build before launch | Strength checked when a password is set |
| 3.9 | Roles (Q108): owner, approver, viewer. In particular, any approver may approve the final gate that releases a bid | As built |
| 3.10 | One shared platform model key versus a key per business (Q104) | One shared key, usage metered per business |
| 3.11 | Is "isolation by row-level security and a per-transaction setting" enough, or do you want a database per business (Q100, Q101)? | Row-level security |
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
* Take database backups; keep the encryption key separately (1.3); run a restore drill (Q5).
* Dependency, secret and static analysis in CI. **CI has never run** (GitHub Actions, Python 3.12, Docker); all results so far are local on Python 3.11 with an embedded PostgreSQL.

## Part 7. Things that could not be verified here (`[U]`): do these on the real systems

* [ ] A **supervised real-model pass** on a non-sensitive tender, reading the audit log (Q21, Q43, Q48, Q58, Q79). Nothing model-facing has run against a real model.
* [ ] **A real send** to your own mailbox with dry-run off, one bid, watched, from a test business (Q71). Real providers differ on authentication, size limits, DKIM and rate limits; check the 10 MB limit (Q66).
* [ ] **A real alert** (`POST /api/notifications/test`) and, if used, a real WhatsApp message (Q73, Q82).
* [ ] Migration 019 on a copy of a **real populated** database (Part 2).
* [ ] Isolation checks against your real deployment: sign in as two test businesses and confirm each sees nothing of the other.
* [ ] Screen-reader and cross-browser checks; an end-to-end suite (Q91). OCR and file-type limits on real documents (Q39, Q41).
* [ ] The CanadaBuys feed shape over time (Q28, Q33); closing times use a fixed UTC-05:00 so near a closing hour in summer a bid may be an hour tighter than it looks (Q68).

## Part 8. Creating a business

1. `python -m govbid.tenancy create-tenant --slug my-business --name "My Business Ltd." --owner-email owner@example.com`
   (or use `/platform`). Businesses are created only by platform staff; there is no self-signup. A new business starts with
   **dry-run on, budgets 0, no channels, an empty knowledge base and autodrive off**, and the owner is made first.
2. Hand the owner their temporary password by a channel other than email to a shared address; they will follow
   `TENANT_ONBOARDING_CHECKLIST.md`.
3. If the business uses WhatsApp, **verify the number** it requested before it routes anywhere (Q98). Check that the
   person really controls the number first.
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
| 9.2 | Nonce-based CSP (Q88); screen-reader and cross-browser check; end-to-end suite (Q91) | Phase 10 |
| 9.3 | Will people use it on a phone (Q90)? | Desktop layout with a simple menu |
| 9.4 | Saving a draft section has no version check, so a second tab or job can overwrite it (Q92) | Screen warns, cannot prevent |
