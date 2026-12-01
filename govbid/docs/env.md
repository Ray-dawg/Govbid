# Environment variables

The single source of truth is `govbid/config.py` (`Settings`). `.env.example` lists every
variable; `govbid/tests/test_hygiene.py` fails if the two ever disagree, and also fails if any
application code reads the environment outside `config.py`.

Behaviour worth knowing:

| Variable | Behaviour |
|---|---|
| `DATABASE_URL` | Required. The API refuses to start without it. Any PostgreSQL with the `pgvector` extension works (Supabase is optional). |
| `LLM_MODEL` | Required for any agent. There is intentionally **no default**; agents refuse to run while it is empty. |
| `ANTHROPIC_API_KEY` | Required for any agent. |
| `EMBEDDING_PROVIDER` / `EMBEDDING_MODEL` | `openai` (needs `OPENAI_API_KEY`) or `voyage` (needs `VOYAGE_API_KEY`). The database column is 1536 wide; a model returning any other width is rejected, not truncated or padded. |
| `SESSION_TTL_HOURS`, `LOGIN_MAX_FAILURES`, `LOGIN_LOCKOUT_MINUTES` | Session lifetime and account lockout. Users live in the database; create the first admin with `python -m govbid.auth create-admin --email you@...`. There is no shared API key and no open mode: every route needs a session except `/api/health`, `/api/auth/login` and the signed WhatsApp webhook. |
| `RATE_LIMIT_DEFAULT`, `RATE_LIMIT_LOGIN`, `RATE_LIMIT_EXPENSIVE`, `RATE_LIMIT_WEBHOOK` | `limits` strings (`5/minute`), enforced per client address and per process. `RATE_LIMIT_EXPENSIVE` covers anything that can start an LLM run. |
| `TRUSTED_PROXY_HOPS` | Number of reverse proxies whose `X-Forwarded-For` is trusted. **Leave 0 unless you are behind that many proxies**, otherwise every client shares the proxy's address. |
| `CORS_ORIGINS` | Comma-separated explicit origins. Wildcards are rejected at startup. |
| `LLM_INPUT_USD_PER_MTOK`, `LLM_OUTPUT_USD_PER_MTOK` | Per-million-token prices used to measure spend. 0 = unknown, and a spend budget then refuses to run. Copy them from your provider's price list; they are never defaulted. |
| `BUDGET_TIMEZONE` | IANA zone whose midnight starts the "per day" budgets (default `America/Toronto`). |
| `WHATSAPP_APP_SECRET`, `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_ALLOWED_SENDERS` | All three are needed for the WhatsApp webhook to do anything. Empty secret or empty allow-list = refuse everything. |

System controls (kill switch, dry-run, unattended value cap, autonomous channels, token and spend
budgets) are NOT environment variables: they live in the database, are changed only by an
authenticated admin through `PUT /api/controls`, and every change is audited. Their shipped
defaults are the restrictive ones: dry-run on, cap 0, no channels, budgets 0 (nothing may spend).
| `SCHEDULER_ENABLED` | Default `false`. |
| `WORKER_ENABLED` | Default `false`. Run the stage-driving worker inside the API process. Production normally runs `python -m govbid.orchestrator.worker` as its own process; several workers are safe. |
| `WORKER_POLL_SECONDS` | Default `2`. How often an idle worker looks for work. |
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
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_SECURITY`, `SMTP_TIMEOUT_SECONDS`, `SUBMISSION_FROM`, `SUBMISSION_COPY_TO` | The email channel. With no `SMTP_HOST` or `SUBMISSION_FROM` it cannot send. `SMTP_SECURITY` is `starttls` (default), `ssl` or `none`; `none` is refused for any host that is not this machine. `SUBMISSION_COPY_TO` (optional) receives a copy of every sent bid. Sending also needs dry-run off, the final approval (or a policy release), and the kill switch off. |
| `NOTIFY_EMAIL_TO`, `NOTIFY_WHATSAPP_TO`, `NOTIFY_FROM`, `NOTIFY_EXTERNAL_MIN_SEVERITY`, `NOTIFY_MAX_EXTERNAL_PER_DAY` | Where alerts go and how many. Every alert is always in the in-app inbox. It ALSO goes out only when a recipient is set here, dry-run is off and the kill switch is off (with dry-run on, the message that would have gone is kept and nothing is sent). Alert emails use the `SMTP_*` settings and `NOTIFY_FROM` (or `SUBMISSION_FROM`). `NOTIFY_WHATSAPP_TO` must also be in `WHATSAPP_ALLOWED_SENDERS`; WhatsApp delivers free-form text only within 24 hours of your last message to the number. Only alerts at or above `NOTIFY_EXTERNAL_MIN_SEVERITY` (`info` < `attention` < `urgent`, default `attention`) leave; at most `NOTIFY_MAX_EXTERNAL_PER_DAY` (default `20`) per channel per 24 hours, urgent alerts exempt. |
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
