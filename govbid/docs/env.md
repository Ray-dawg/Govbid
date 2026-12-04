# Environment variables

The single source of truth is `govbid/config.py` (`Settings`). `.env.example` lists every
variable; `govbid/tests/test_hygiene.py` fails if the two ever disagree, and also fails if any
application code reads the environment outside `config.py`.

Behaviour worth knowing:

| Variable | Behaviour |
|---|---|
| `DATABASE_URL` | Required. The API and the worker refuse to start without it, **and refuse to start if it connects as a role that row-level security does not bind** (a superuser, a role with `BYPASSRLS`, or the owner of the tables). Connect as the unprivileged application role `govbid_app` (created by migration 019 without a login: the operator gives it one, `ALTER ROLE govbid_app LOGIN PASSWORD '...'`). Any PostgreSQL with the `pgvector` extension works. |
| `DATABASE_MIGRATION_URL` | The table owner's connection, used only by `python -m govbid.db.migrate` (and by nothing at run time). When empty, migrations use `DATABASE_URL`, which is only possible in development with `DB_ALLOW_PRIVILEGED_ROLE`. |
| `DB_ALLOW_PRIVILEGED_ROLE` | Development and tests only: lets the application start as a privileged role (with a warning). **Refused at startup when `APP_ENV=production`.** |
| `CREDENTIAL_ENCRYPTION_KEY` | A Fernet key (`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`). Encrypts each business's bid-mailbox password at rest; the ciphertext is bound to the business and the channel, and the password is never returned by the API or logged. Without it no mailbox password can be stored or used. Losing it means every business must re-enter its mailbox password. |
| `LLM_MODEL` | Required for any agent. There is intentionally **no default**; agents refuse to run while it is empty. |
| `ANTHROPIC_API_KEY` | Required for any agent. |
| `EMBEDDING_PROVIDER` / `EMBEDDING_MODEL` | `openai` (needs `OPENAI_API_KEY`) or `voyage` (needs `VOYAGE_API_KEY`). The database column is 1536 wide; a model returning any other width is rejected, not truncated or padded. |
| `SESSION_TTL_HOURS`, `LOGIN_MAX_FAILURES`, `LOGIN_LOCKOUT_MINUTES` | Session lifetime and account lockout. A user belongs to ONE business; the platform operator creates a business and its owner with `python -m govbid.tenancy create-tenant` (and platform staff with `create-staff`); a business's owner adds its own people in the app. Sessions are an HttpOnly, SameSite=Strict cookie plus a CSRF token the page sends back in `X-CSRF-Token` (API clients may use the bearer transport, which needs no CSRF). Every route needs a session except `/api/health`, `/api/auth/login`, the platform sign-in and the signed WhatsApp webhook. |
| `SESSION_COOKIE_SECURE` | Default `true`: the session cookie is only sent over HTTPS. Set `false` only for plain-http local development. |
| `PLATFORM_SESSION_TTL_HOURS` | Lifetime of a platform staff session (default shorter than a business's). Platform staff are a separate set of accounts and cannot sign in to a business. |
| `MFA_ISSUER` | Default `GovBid`. The name an authenticator app shows beside the code. A second factor (TOTP) is **required** of every platform staff member, every business owner and everyone who holds the release permission; the secret is sealed with `CREDENTIAL_ENCRYPTION_KEY`, so without that key those people cannot sign in at all (fail closed). |
| `MFA_CHALLENGE_SECONDS` | Default `300` (60 to 900). How long a sign-in that has shown its password may take to show its second factor. |
| `MFA_ALLOW_UNENROLLED` | Development and tests only: a person who must have a second factor but has not set one up may sign in with the password alone (a person who has set one up is still always asked). **Refused at startup when `APP_ENV=production`.** |
| `SUPPORT_GRANT_MAX_HOURS` | The longest a business owner may let platform staff look at its bid content: default and ceiling **72** (a larger value is refused at start-up, and the database refuses a grant of more than 72 hours whatever this says). Only an owner gives a grant, it is read-only, it can be taken back at any time, and every use is audited on both the business's and the platform's trail. |
| `METRICS_TOKEN` | The secret a metrics scraper sends (`Authorization: Bearer ...`) to read `/api/metrics` (Prometheus text format: request counts by route template, job and escalation counts, model tokens and cost, the platform's switches, how stale the tender feed is, audit-chain health; never any business's content). **Empty = the endpoint is not served at all.** Alert rules for these metrics are in `ops/alerts.yml`. |
| `PG_BIN_DIR` | Where `pg_dump` and `pg_restore` are, for `python -m govbid.ops.backup` (backup, verify, restore one business). Empty = on the PATH. |
| `BACKUP_SIGNING_KEY` | Signs every backup the tool makes (an HMAC over the dump and its manifest). **Keep it off the backup store**, so that someone who can write to the store but does not hold the key cannot make a backup that restores. Empty = unsigned backups, which `verify` and `restore-tenant` refuse unless told `--allow-unsigned`. |
| `SMTP_ALLOW_PRIVATE_HOSTS` | Development and tests only: lets a business's mailbox point at this machine (the SSRF guard otherwise allows public addresses on ports 25/465/587/2525 only). **Refused at startup when `APP_ENV=production`.** |
| `RATE_LIMIT_DEFAULT`, `RATE_LIMIT_LOGIN`, `RATE_LIMIT_EXPENSIVE`, `RATE_LIMIT_WEBHOOK` | `limits` strings (`5/minute`), enforced per client address and per process. `RATE_LIMIT_EXPENSIVE` covers anything that can start an LLM run. |
| `TRUSTED_PROXY_HOPS` | Number of reverse proxies whose `X-Forwarded-For` is trusted. **Leave 0 unless you are behind that many proxies**, otherwise every client shares the proxy's address. |
| `CORS_ORIGINS` | Comma-separated explicit origins. Wildcards are rejected at startup. |
| `LLM_INPUT_USD_PER_MTOK`, `LLM_OUTPUT_USD_PER_MTOK` | Per-million-token prices used to measure spend. 0 = unknown, and a spend budget then refuses to run. Copy them from your provider's price list; they are never defaulted. |
| `BUDGET_TIMEZONE` | IANA zone whose midnight starts the "per day" budgets (default `America/Toronto`). |
| `WHATSAPP_APP_SECRET`, `WHATSAPP_VERIFY_TOKEN` | Both are needed for the WhatsApp webhook to do anything (one signed webhook for the platform). Which business a message belongs to is decided by the sender's number: a business requests its numbers in the app, platform staff verify them, and a number routes to exactly one business. An unknown or unverified sender is ignored. |

Platform policy (also NOT environment variables, so that no deployment setting can quietly change them): on the platform's controls (`/api/platform/controls`, platform staff only) are three more settings that no business can override. **Unattended release is OFF** by default (every bid is released by a person, whatever a business's own settings say; the database refuses a policy release while it is off). **WhatsApp is OFF** by default (a business gets email alerts and the in-app inbox only; no number is accepted or routed). **Retention** is 30 days: a business that has been closed is deleted for good that many days after it was closed, the number being fixed when it is closed.

Controls (kill switch, dry-run, unattended value cap, autonomous channels, token and spend budgets)
are NOT environment variables: they live in the database at two levels and are changed only by an
authenticated person, with every change audited. Each business has its own (`PUT /api/controls`, owners
only). The platform has a global kill switch and a global daily token ceiling (`/api/platform/controls`,
platform staff only) that override every business: the effective kill switch is the business's OR the
platform's OR the business being suspended. The shipped defaults are the restrictive ones: dry-run on,
cap 0, no channels, budgets 0 (nothing may spend), and a platform ceiling of 0 until the operator sets it.
| `SCHEDULER_ENABLED` | Default `false`. |
| `WORKER_ENABLED` | Default `false`. Run the stage-driving worker inside the API process. Production normally runs `python -m govbid.orchestrator.worker` as its own process; several workers are safe. |
| `WORKER_POLL_SECONDS` | Default `2`. How often an idle worker looks for work. |
| `WORKER_HEARTBEAT_FILE` | Default `var/worker.heartbeat`. A file the worker touches whenever the database answered (after a whole tick, and during a long job). The container health check `python -m govbid.orchestrator.worker --health` fails when it is missing or older than a minute (or ten poll intervals), so a worker that has lost its database is replaced instead of looking idle. |
| `JOB_LEASE_SECONDS` | Default `120`. A running job's lease; a worker that stops heartbeating loses it and the job is retried elsewhere. |
| `JOB_MAX_ATTEMPTS` | Default `3`. Attempts per job (a crash counts) before the bid is escalated to a human. |
| `JOB_RETRY_BASE_SECONDS` / `JOB_RETRY_MAX_SECONDS` | Defaults `30` / `900`. Exponential backoff between attempts. |
| `JOB_HALT_RECHECK_SECONDS` | Default `60`. While the kill switch or a budget halts work, jobs are re-checked this often; no attempt is consumed. |
| `INGEST_ENABLED` | Default `false`. Ingest the CanadaBuys open-tender feed every `INGEST_INTERVAL_MINUTES` (default `60`, minimum `15`) from the in-process scheduler (needs `SCHEDULER_ENABLED=true`). Manual runs (`python -m govbid.ingestion run`, `POST /api/ingestion/runs`) always work. The feed URLs are fixed in code to the official `canadabuys.canada.ca` open-data files. |
| `INGEST_USER_AGENT` | Sent with every request. Add a contact address or URL so the site operator can reach you. |
| `INGEST_MIN_REQUEST_INTERVAL_SECONDS`, `INGEST_TIMEOUT_SECONDS`, `INGEST_MAX_BYTES` | Politeness (default 5 s between requests to a host), request timeout, and the largest file accepted. |
| `INGEST_MIN_ROWS_RATIO`, `INGEST_MAX_REJECT_RATIO` | Fail-closed sanity checks: a snapshot with fewer rows than this share of the previous one (default `0.5`), or with more rejected rows than this share of the file (default `0.05`), is refused whole. |
| `AWARDS_SCRAPE_ENABLED` | Default `false`. The legacy contract-awards scrapers read CanadaBuys web pages (not the open-data files) for price benchmarks. They only run when this is on (and the scheduler is). |
| `DOCUMENT_FETCH_IGNORE_ROBOTS` | Default `false`. Tender attachments are fetched only from two fixed Government of Canada hosts and only where that host's `robots.txt` allows this client. At the time of writing both disallow generic clients entirely, so by default nothing is downloaded automatically: documents are recorded as *blocked* and the tender goes to the human queue with a link (OPEN_QUESTIONS 36). Setting this `true` is the owner's decision after the legal review; each fetch made under it is audited. |
| `DOCUMENT_STORE_DIR` | Default `var/documents`. Where original documents are kept, content-addressed by SHA-256 (local disk; swapping in object storage means replacing `govbid.documents.storage`). |
| `DOCUMENT_MAX_BYTES`, `DOCUMENT_MAX_PAGES` | Largest single file accepted (default 60 MiB) and most pages read from one document (default 1500). A document over either limit is recorded as failed and the tender goes to a human. |
| `DOCUMENT_MAX_ARCHIVE_MEMBERS`, `DOCUMENT_MAX_UNPACKED_BYTES`, `DOCUMENT_MAX_ARCHIVE_DEPTH` | Zip-bomb limits (defaults 200 members, 300 MiB unpacked, 2 levels of nesting). Exceeding one fails the archive; nothing is partially trusted. |
| `DOCUMENT_OCR_ENABLED`, `DOCUMENT_OCR_MAX_PAGES` | OCR for scanned pages (default on, 80 pages). It also needs an engine installed (`pip install rapidocr-onnxruntime`); with none, a scanned document is recorded as unreadable and the tender goes to a human. |
| `PREPARE_ENABLED`, `PREPARE_INTERVAL_MINUTES`, `PREPARE_BATCH_SIZE` | Default off. Scheduled preparation (download, parse, classify) of in-scope tenders that have not been prepared for their current version, a few at a time. `python -m govbid.documents prepare` and `POST /api/bids/{id}/prepare` always work. |
| `CLASSIFY_LLM_ENABLED` | Default `false`. The classifier's language-model second stage, used only when the rules find no evidence. Needs `LLM_MODEL`, `ANTHROPIC_API_KEY` and a non-zero budget; without any of them the tender stays UNKNOWN for a human. |
| `BID_MIN_HOURS_TO_CLOSE` | Default `72`. A tender closing sooner than this many hours from now is a hard stop (no bid): a real bid cannot be prepared and approved in time. Closing times in the feed use a fixed UTC-05:00, so keep a margin. |
| `REQUIREMENTS_LLM_ENABLED`, `REQUIREMENTS_MAX_WINDOWS` | Default `false` / `15`. The model stage of requirement extraction; rules always run. Every model item must quote the document word for word or it is rejected. A tender with more relevant text than `REQUIREMENTS_MAX_WINDOWS` windows is recorded as incompletely extracted. Needs `LLM_MODEL`, `ANTHROPIC_API_KEY` and a non-zero budget. |
| `SUBMISSION_MAX_MESSAGE_MB`, `SUBMISSION_MAX_FILE_MB`, `SUBMISSION_MIN_MINUTES_BEFORE_CLOSE` | Defaults `10` / `8` / `15`. The most the finished email may weigh once its attachments are encoded (a tender that states a smaller limit wins), the largest single file, and how close to the closing time a bid may still be sent. A package over a limit is blocked and goes to a person. |
| `SMTP_TIMEOUT_SECONDS` | Timeout for a mail conversation. The mail server, port, security, username, password, from-address and copy-to address are **not environment variables any more**: each business has its own bid mailbox (Settings > Mailboxes and alerts), vetted for safe addresses when it is set and again every time it is connected to. `security: none` is refused for any host that is not this machine. A bid is sent only from the mailbox of the business whose legal name is on the package. Sending also needs that business's dry-run off, the final approval (or a policy release), and both kill switches off. |
| `NOTIFY_EXTERNAL_MIN_SEVERITY`, `NOTIFY_MAX_EXTERNAL_PER_DAY` | Platform defaults for how loud alerts may be (`info` < `attention` < `urgent`, default `attention`; at most 20 per channel per 24 hours, urgent alerts exempt). A business may tighten them in its own settings. Alert recipients (email, WhatsApp) are the business's own channel settings, not environment variables. Every alert is always in the in-app inbox; it ALSO goes out only when a recipient is set, the business's dry-run is off and neither kill switch is on. |
| `NOTIFY_MAX_AGE_HOURS` | Default `24`. An alert older than this, or out of date (a closing-time warning after the closing time, an item since resolved), is never sent outside; it stays in the inbox. This is what stops alerts held back by the kill switch or a setup problem from going out later as if they were news. When dry-run is switched off, alerts still within this age that were only rehearsed are queued. |
| `DEADLINE_REMINDER_HOURS`, `NOTIFY_EVENT_LOOKBACK_HOURS`, `TRACKING_SWEEP_SECONDS` | Defaults `168,72,24,4,1` / `48` / `60`. Hours before the closing time at which a bid still in progress raises a reminder (only the tightest threshold already passed fires, and a moved closing time starts the reminders again); how far back the sweep looks for tender changes it has not yet told you about; how often a worker looks. |
| `ACK_EXPECTED_HOURS`, `OUTCOME_FOLLOWUP_DAYS` | Defaults `24` / `30`. A bid sent by email with no buyer reply recorded after this many hours is raised (acceptance by the mail server is not receipt by the buyer); a submitted bid with no outcome this many days after closing is raised once. |
| `WHATSAPP_API_BASE` | Default Meta's Graph API. Only changed to point the tests at a local server. |
| `COST_MULTIPLIER` | Interim pricing assumption, removed in Phase 6. |

Database tooling:

```bash
python -m govbid.db.migrate up       # apply pending migrations, then idempotent reference seeds
python -m govbid.db.migrate status   # applied / pending / DRIFT per migration
```

Migrations are forward-only; an applied migration that is later edited is reported as `DRIFT`
and the runner refuses to continue.
