# OPEN QUESTIONS

Decisions that were not covered by the owner record and where a wrong guess would be costly. For
each: what I did (the most conservative option) and what the owner should confirm. Newest first
within a phase.

> **Filed for deployment.** Every open question and owner action is filed in the two checklists (`PLATFORM_OPERATOR_CHECKLIST.md`, `TENANT_ONBOARDING_CHECKLIST.md`) with the conservative default that applies until it is settled. Nothing here blocks development.

> **Phase 9M classification.** Every item is marked **[PLATFORM]** (the owner decides once, for everyone),
> **[TENANT]** (each business decides; it is a tenant setting or tenant-owned data with the conservative default
> shown) or **[OBSOLETE]** (answered or no longer applies; kept for the record). Items 1-94 were classified in this
> phase and 95-108 were added by it: **77 PLATFORM, 22 TENANT, 9 OBSOLETE** (108 in
> all). **Phase 10 decided 95, 97, 98, 102, 106 and 108 (the owner's answers are written into them) and added 109-116, all PLATFORM** (116 in all: 85 PLATFORM, 22 TENANT, 9 OBSOLETE). **Phase 11 built the second factor (107, 117) and added 117-120, all PLATFORM** (so 120 in all: 89 PLATFORM, 22 TENANT, 9 OBSOLETE). Where a TENANT item says a setting is "not built", the default shown is what happens today.
> The checklists that replace `DEFERRED_TO_DEPLOYMENT.md` are `PLATFORM_OPERATOR_CHECKLIST.md` and
> `TENANT_ONBOARDING_CHECKLIST.md`.

<details>
<summary>Classification table (items 1-94)</summary>

| # | Class | Where it lives / the safe default |
|---|---|---|
| 1 | TENANT | the business's legal name and number are its own verified `kb_facts` (`legal_name`); starts empty and unverified |
| 2 | PLATFORM | `LLM_MODEL` and the platform's Anthropic key; no default, agents refuse until set (see 104) |
| 3 | TENANT | `system_controls.unattended_value_cap`, per tenant, default 0 |
| 4 | TENANT | tenant setting `interest` (departments, categories, keywords) plus the value cap; default empty filter. A UNSPSC/GSIN allow-list is not built as a setting: anything unmatched still goes to a person |
| 5 | PLATFORM | forward-only, checksummed migrations are a platform operations choice |
| 6 | PLATFORM | the operator confirms no database from the original repo exists; migration 019 only moves databases made by 000-018 |
| 7 | PLATFORM | whether the platform offers the WhatsApp channel at all; a business then opts in through its own `whatsapp` channel (off by default) |
| 8 | PLATFORM | region and provider of the database, model and embeddings are the platform's; each business is told in onboarding |
| 9 | PLATFORM | delete the unverified sample fixtures if they were never the owner's |
| 10 | OBSOLETE | closed in Phase 6: pricing comes only from the tenant's rate card (see 56) |
| 11 | TENANT | per-tenant `daily_token_budget`, `per_bid_token_budget` and USD budgets, all default 0; the platform's own ceiling is a separate setting (103) |
| 12 | TENANT | per-tenant `dry_run`, default on (a new business starts on); unattended cap 0 and no channels likewise |
| 13 | PLATFORM | the Meta app secret, verify token and webhook belong to the one platform app; the numbers a business listens on are the tenant's `whatsapp` channel (see 98) |
| 14 | PLATFORM | the per-gate rejection mapping is the same code for everyone (`orchestrator/gates.py`) |
| 15 | PLATFORM | `LOGIN_MAX_FAILURES` / `LOGIN_LOCKOUT_MINUTES` apply to every account |
| 16 | PLATFORM | `TRUSTED_PROXY_HOPS` and a shared rate-limit store |
| 17 | OBSOLETE | answered by Phase 9M: roles are owner, approver and viewer (see 108) |
| 18 | OBSOLETE | answered by Phase 9M: HttpOnly cookie with CSRF (see 85) |
| 19 | PLATFORM | off-box copy of the audit logs and a non-owner application role; the application role now exists (`govbid_app`). Retention is 97 |
| 20 | OBSOLETE | informational (behaviour changes already shipped); nothing left to decide |
| 21 | PLATFORM | a supervised real-model pass is the operator's, once, before any tenant goes live |
| 22 | TENANT | per-bid `autodrive`, default off; whether DIRECT bids are opted in automatically stays a tenant decision, default no |
| 23 | PLATFORM | confirmed by the owner; the behaviour is one code path for all tenants |
| 24 | PLATFORM | confirmed by the owner; `JOB_MAX_ATTEMPTS` and backoff are platform settings |
| 25 | PLATFORM | decided: the worker is its own process; one worker serves every tenant (see the operator checklist) |
| 26 | OBSOLETE | closed in Phase 9: the screens poll the job |
| 27 | TENANT | tenant `interest` decides which shared tenders become its bids; which standing offers or supply arrangements it holds are its own facts. A setting to hide RFIs and ACANs is not built; they stay visible and never eligible for the autonomous path |
| 28 | PLATFORM | closing times in the shared feed are a fixed UTC-05:00 |
| 29 | PLATFORM | `INGEST_USER_AGENT` and the polite-access limits; ingestion is a shared job |
| 30 | PLATFORM | the platform kill switch governs ingestion; a manual run still works |
| 31 | PLATFORM | what an amendment does to a bid is one rule; it acts on each tenant's own bids under that tenant's scope |
| 32 | PLATFORM | shared tenders are not merged; the same solicitation held by two businesses is handled by the overlap rule (95) |
| 33 | PLATFORM | shared-feed history |
| 34 | PLATFORM | language detection is part of shared classification |
| 35 | PLATFORM | `AWARDS_SCRAPE_ENABLED` feeds the shared awards table; off |
| 36 | PLATFORM | robots.txt policy and `DOCUMENT_FETCH_IGNORE_ROBOTS` are legal decisions for the one fetcher |
| 37 | PLATFORM | DIRECT is a property of the shared tender text, the same for every business |
| 38 | TENANT | tenant `interest` filter cuts the queue; default empty (every tender in scope), the business should set one in onboarding |
| 39 | PLATFORM | OCR engine and limits |
| 40 | PLATFORM | object storage provider and residency; local layout is `shared/` and `tenants/<id>/` (see 102) |
| 41 | PLATFORM | unsupported file types |
| 42 | PLATFORM | the classification labels are shared test material |
| 43 | PLATFORM | the classification model stage is off and shared |
| 44 | PLATFORM | how a person's classification stands and expires is one rule |
| 45 | TENANT | tenant setting `min_hours_to_close` (may only raise the platform floor `BID_MIN_HOURS_TO_CLOSE`, default 72). The security-requirement exclusion stays a platform rule for now: not tenant-settable, which is the conservative reading |
| 46 | TENANT | each business's own verified facts decide what it can claim; empty on creation |
| 47 | OBSOLETE | a one-off measurement of the feed on 2026-11-30 |
| 48 | PLATFORM | requirement extraction is a pure function of the tender, shared |
| 49 | TENANT | `bid_state` scope decision per tenant (the `scope_decision` row); default undecided |
| 50 | PLATFORM | value extraction is shared; it matters to a business only once it sets a cap |
| 51 | PLATFORM | no override of a hard stop exists for anyone; adding one is a platform decision |
| 52 | OBSOLETE | informational; the recommendation is kept per bid and the approval is still a person's |
| 53 | TENANT | the knowledge base and rate card start empty for every new business |
| 54 | PLATFORM | the citation rule and the prose check are the same for everyone |
| 55 | PLATFORM | the blocking rules for drafts are one code path |
| 56 | TENANT | the rate card is the tenant's; deleting the old benchmark library is a platform clean-up |
| 57 | TENANT | drafts are English-only today for every business; a bilingual setting is not built, and French-only tenders still go to a person |
| 58 | PLATFORM | the writer and pricing agents have only run against a scripted model; the operator runs the real pass |
| 59 | TENANT | verification is owner-only while entering a fact needs only an approver, so two people can be used; a rule forcing a second person is not built, default off |
| 60 | TENANT | expiry of a business's own facts: still checked, not announced. No warning is built yet |
| 61 | PLATFORM | which adapters exist; email only. Whether a business enables it is its own `bid_email` channel (off by default) |
| 62 | PLATFORM | the meaning of 'sent' and the never-retry rule |
| 63 | PLATFORM | rehearsal behaviour is one rule; whether a business is in dry-run is Q12 |
| 64 | PLATFORM | what the package is; the old assembly code is a platform clean-up |
| 65 | TENANT | the legal name on the package must equal the verified `legal_name` and the sending mailbox's tenant (hard failure on mismatch) |
| 66 | PLATFORM | `SUBMISSION_MAX_MESSAGE_MB` and `SUBMISSION_MAX_FILE_MB`; the 10 MB figure is still an assumption |
| 67 | TENANT | per-tenant `autonomous_channels` and `unattended_value_cap`; default none and 0. The `.gc.ca`/`.canada.ca` address rule is a platform rule. Overlap bids are excluded (95) |
| 68 | PLATFORM | `SUBMISSION_MIN_MINUTES_BEFORE_CLOSE` |
| 69 | TENANT | each business's own `bid_email` channel: its host, From address, sending domain, optional copy-to; password encrypted and never returned |
| 70 | PLATFORM | no malware scan on uploads |
| 71 | PLATFORM | no real send has ever been made; the first one is a platform test before any tenant goes live, then a tenant one (see the onboarding checklist) |
| 72 | TENANT | tenant settings `notify_min_severity` (never below the platform floor) and `notify_max_per_day`, plus the tenant's `notify` channel; default: in-app inbox only |
| 73 | PLATFORM | one WhatsApp business account; templates are registered once by the operator |
| 74 | PLATFORM | the lost-versus-repeated rule |
| 75 | PLATFORM | `DEADLINE_REMINDER_HOURS` |
| 76 | TENANT | alert times are UTC for everyone; a per-business time zone is not built |
| 77 | PLATFORM | after submission only a person records verdicts; the system records two facts |
| 78 | TENANT | a business's own buyer-reply mailbox is not read; `ACK_EXPECTED_HOURS` is a platform number |
| 79 | PLATFORM | advisory agent on the platform key, on demand, read-only |
| 80 | OBSOLETE | a one-off first sweep after an upgrade |
| 81 | PLATFORM | a worker must be running |
| 82 | PLATFORM | nothing has reached a real inbox or phone; the operator's test, then each tenant's |
| 83 | PLATFORM | what the database enforces (and `recorded_by` is session text) |
| 84 | PLATFORM | a crashed advisory job |
| 85 | OBSOLETE | resolved in Phase 9M: HttpOnly SameSite=Strict cookie plus a CSRF double-submit token |
| 86 | PLATFORM | what was removed from the prototype is a product decision |
| 87 | PLATFORM | `API_BASE_URL` and HTTPS in front of both |
| 88 | PLATFORM | nonce-based CSP |
| 89 | PLATFORM | the dev stack is synthetic and must never be deployed |
| 90 | PLATFORM | mobile layout is a product decision (the one-role half is obsolete, see 108) |
| 91 | PLATFORM | no screen-reader audit or committed end-to-end suite |
| 92 | PLATFORM | saving a draft section does not check its version |
| 93 | PLATFORM | 'mark all as read' is global for the tenant, which is the screen's behaviour |
| 94 | PLATFORM | resolving a queue item can restart opted-in work |

</details>

## Phase 0

1. **[TENANT]** **Bidding entity details.** The owner record gives the legal name only ("Ray's G-contracting
   Service Corp"); the business number was blank.
   *Done:* the `company_profile` row carries only that name, `verified=false`, every other field NULL.
   No registration, certification, clearance or personnel is asserted anywhere.
   *Owner:* supply the business number and any registrations *with evidence* when the Phase 6
   knowledge base exists. Until then drafts cannot assert any company fact.

2. **[PLATFORM]** **LLM model id.** Blank in the owner record.
   *Done:* `LLM_MODEL` is configuration with no default; agents raise `ConfigError` and the API
   returns 503/409 rather than guessing. Nothing in the code names a model (a test enforces it).
   *Owner:* choose the model and set `LLM_MODEL` + `ANTHROPIC_API_KEY` before any agent can run.

3. **[TENANT]** **Bid value cap for unattended actions** is blank, so the default **0** applies: nothing may act
   unattended. (Phase 1 stores it in `system_controls.unattended_value_cap`, default 0, with the enforcement function `unattended_allowed()` ready for the Phase 7 adapters.)

4. **[TENANT]** **Tender scope identifiers.** The owner record says goods, services, and goods related to
   services, but gives no UNSPSC/GSIN list and no value ceiling.
   *Plan:* in Phases 4-5 the scope hard stop will **fail closed**: a tender whose category cannot
   be matched to an explicit allow-list goes to the human queue. The allow-list and value ceiling
   will be a settings table the owner edits.
   *Owner:* provide the UNSPSC/GSIN families and a ceiling, or approve starting with "everything
   goes to the human queue".

5. **[PLATFORM]** **Forward-only migrations.** There is no `down`. The previous runner's rollback only deleted the
   tracking row and never reverted schema, so it was not a real rollback either.
   *Done:* applied migrations are checksummed; editing one is refused. Recovery path = restore a
   backup + ship a new forward migration.
   *Owner:* confirm this is acceptable, and confirm backups exist for whichever database you use.

6. **[PLATFORM]** **Was any database ever provisioned from the original repo?** I assumed no (single commit, no
   deployment evidence). Migrations 005 and 009 were edited (005 idempotent, 009 had invalid SQL).
   If an old database exists, do **not** point the new runner at it: it has no record of 000-010 and
   would try to apply them on top of the old schema. Tell me and I will write an adoption
   migration instead.

7. **[PLATFORM]** **WhatsApp channel.** The owner record says single operator with the web UI as the product
   surface; the original code also exposes a WhatsApp webhook that is currently exempt from auth
   and unsigned (open item #4, Phase 1).
   *Done in Phase 1:* the webhook now requires Meta's HMAC signature and a sender allow-list and
   refuses everything when the app secret is not configured (see question 13).
   *Owner:* do you want the channel at all? Removing it shrinks the attack surface.

8. **[PLATFORM]** **Data residency for tender text and company data.** The embedding provider (OpenAI/Voyage) and
   the LLM provider receive tender and company text outside Canada unless arranged otherwise, and
   the PRD claimed Canadian residency.
   *Done:* nothing sends data anywhere in this phase (all external calls are faked in tests).
   *Owner:* decide before any live run; choose the Postgres host region accordingly.

9. **[PLATFORM]** **"Myra AI Inc." sample content.** The original seed data described a different company with
   specific people, clearances and results. It is no longer seeded; it is kept under
   `govbid/tests/fixtures/unverified_dev_seeds/` as unverified sample test material only.
   *Owner:* if that was a prior/alternate entity of yours, say so; otherwise it can be deleted.

10. **[OBSOLETE]** **Interim pricing.** `COST_MULTIPLIER` (a made-up 35% margin) and benchmark-percentile pricing
    still exist and still price at $0 when no benchmark exists. They violate the "rate card only"
    rule and are scheduled for removal in Phase 6; until then no price they produce may be used.

## Phase 1

11. **[TENANT]** **Budgets default to 0, so nothing can spend until you set them.** The owner record gave no
    token or spend limits. The conservative reading of "budgets per bid and per day" is that a
    missing budget means no budget to spend.
    *Done:* `daily_token_budget` and `per_bid_token_budget` default to 0 and are always enforced;
    every agent run and every copilot/WhatsApp reply is refused (before any model call) until you
    set them. Spend budgets (USD) are optional (0 = not enforced) but, once set, require
    `LLM_INPUT_USD_PER_MTOK` / `LLM_OUTPUT_USD_PER_MTOK`, otherwise they refuse rather than guess.
    *Owner:* choose the numbers (suggest starting low and raising after you see real usage) via
    `PUT /api/controls`. I did not invent defaults.

12. **[TENANT]** **Dry-run is ON by default.** Nothing outbound (WhatsApp replies now, email in Phase 7) leaves
    the system while it is on; the intended message is written to the audit log as `would_send`.
    *Owner:* turn it off in `/api/controls` only when you want real messages, and only after the
    WhatsApp credentials are real. Unattended value cap (default 0) and autonomous channels
    (default none) are in the same table and enforce the owner decisions "cap blank = 0" and
    "autonomous channels: none".

13. **[PLATFORM]** **WhatsApp channel needs three settings or it stays off:** `WHATSAPP_APP_SECRET`,
    `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_ALLOWED_SENDERS`. Question 7 still stands (do you want the
    channel at all?); Phase 1 only made it safe to leave on. The sender's phone number is no
    longer sent to the model provider.

14. **[PLATFORM]** **Where a rejection sends the bid ("return the bid to the prior stage").** My reading, per
    gate: `qualification` rejected -> stays at `discovered` (there is nothing earlier) with the
    feedback attached; `compliance` rejected -> back to `decomposition` (drafting is re-run);
    `review` rejected -> back to `drafting`; `submission` (Phase 7) -> back to `review`. Feedback
    is stored in `bid_feedback` and handed to the agents that re-run.
    *Owner:* confirm or correct the mapping (it lives in one table, `orchestrator/gates.py`).

15. **[PLATFORM]** **Account lockout can be used against you.** 5 wrong passwords lock the account for 15
    minutes (`LOGIN_MAX_FAILURES`, `LOGIN_LOCKOUT_MINUTES`); the login endpoint is also limited to
    5/min per address. Anyone who knows the operator's email could lock you out repeatedly. I kept
    lockout because the alternative (unlimited guessing per account) is worse for a single
    high-privilege account. *Owner:* if you would rather rely on the rate limit alone, set
    `LOGIN_MAX_FAILURES` very high.

16. **[PLATFORM]** **Rate limits are per process and per client address.** Behind a reverse proxy you must set
    `TRUSTED_PROXY_HOPS` to the number of proxies, otherwise every user shares the proxy's
    address; with several worker processes each enforces its own window. A shared store is a
    Phase 10 item.

17. **[OBSOLETE]** **One role.** `users.role` only allows `admin` (owner decision: single operator). Adding a
    read-only or second role later needs a migration and a decision about what each may approve.

18. **[OBSOLETE]** **Session transport.** Sessions are bearer tokens (12h, no refresh). The frontend (Phase 9)
    must decide between keeping the token in memory (lost on reload) or an HttpOnly cookie
    (needs CSRF protection and a CORS-with-credentials change). Not decided now.

19. **[PLATFORM]** **The audit log is tamper-evident, not tamper-proof.** The database refuses edits and
    deletes and the hash chain exposes any change made by someone with table-owner rights, but an
    owner could still disable the triggers. For production use a non-owner application role and
    copy the log off the database host (Phase 10). *Owner:* decide where the off-box copy goes and
    how long records must be retained.

20. **[OBSOLETE]** **Behaviour changes you may notice.** A tool failure (database down, unreadable document,
    provider error) now ends the agent's run with an error instead of being reported to the model
    to "work around". The pricing agent has no tool that writes a price (so no $0 line items; real
    pricing is Phase 6). `IngestionAgent` is no longer started by any path (uploads and WhatsApp
    PDFs create bids deterministically); its replacement is Phase 4.

21. **[PLATFORM]** **Everything LLM-facing is untested against a real model.** See PROGRESS.md "Deferred".
    Before trusting any agent output, run a supervised pass with a real `LLM_MODEL` on a
    non-sensitive tender and read the audit log (`GET /api/audit`) to see exactly what it did.

## Phase 2 (orchestrator)

22. **[TENANT]** **Unattended driving is opt-in per bid, default off.** Nothing is driven until you call
    `PUT /api/bids/{id}/autodrive {"enabled": true}`. The alternative (drive every ingested bid)
    spends money on bids nobody chose, and classification (Phase 4) does not exist yet to decide
    which bids are eligible. *Conservative choice made.* *Owner:* once Phase 4 exists, say whether
    DIRECT bids should be opted in automatically.

23. **[PLATFORM]** **What a rejection does.** A rejection that sends the bid to an earlier stage (compliance ->
    decomposition, review -> drafting) re-runs those agents by itself, with your feedback, if the
    bid is opted in. A rejection that leaves the bid where it is (qualification) switches
    unattended driving **off** and waits for you, because re-running the same agent on the same
    tender with "out of scope" would usually give the same answer and cost money. You can ask for
    another pass with `POST /api/bids/{id}/advance`. *Owner:* confirm, or say which gates should
    loop automatically.

24. **[PLATFORM]** **Retry limits.** A failing step is tried `JOB_MAX_ATTEMPTS` (3) times with backoff 30 s, 60 s,
    ... capped at 15 min, then the bid is escalated and not touched again until a human resolves
    it. A killed worker counts as an attempt. The kill switch and spent budgets do not count: they
    pause the work, re-checked every `JOB_HALT_RECHECK_SECONDS` (60). There is no cap on
    reject-and-re-run loops by a human (each needs you; the per-bid token budget bounds the
    cost). *Owner:* adjust the numbers or ask for a cap.

25. **[PLATFORM]** **Where the worker runs.** Recommended for production: a separate worker process
    (`python -m govbid.orchestrator.worker`; `docker compose` has a `worker` service); several
    are safe. `WORKER_ENABLED=true` runs one inside the API process, fine for a single operator,
    but an API restart then interrupts a running stage (it is recovered, not lost). *Owner:*
    decide, and say whether the budgets you set should cover unattended runs.

26. **[OBSOLETE]** **`/advance` changed meaning.** It used to run the LLM inside the HTTP request; it now queues
    one run and returns 202 with a job id. The frontend (Phase 9) must poll the job or the bid.

## Owner decisions received (after Phase 2)

* **Q23 confirmed:** rejecting at compliance or review sends the bid back and re-runs it with the
  feedback (if opted in); rejecting at qualification keeps it in place and switches autodrive off.
* **Q24 confirmed:** retry defaults stay at 3 attempts, 30 s backoff doubling to a 15 min cap.
* **Q25 decided:** the worker runs as its own process (`python -m govbid.orchestrator.worker`);
  `WORKER_ENABLED` stays false in the API process.
* **Phase 1 owner actions (admin account, `LLM_MODEL`/`ANTHROPIC_API_KEY`, budgets, WhatsApp
  secrets, Q14/Q15) are deferred by the owner to the end, "at full testing".** Until then every
  phase is built and tested against the local database and scripted/recorded fixtures only, and
  nothing can spend (budgets are 0) or send (dry-run on).

## Phase 3 (ingestion)

27. **[TENANT]** **Which notices become bids.** Every notice in the open-tender feed is stored (so amendments and
    cancellations are tracked). A notice becomes a *bid* (`discovered`, not driven) unless it is
    **construction only** (owner scope: goods, services, goods related to services). Construction
    mixed with other categories, or no category at all, is `unknown`: it becomes a bid and a human
    decides. Nothing else is filtered yet, so the feed's **notice types that are not an ordinary
    competitive bid** (Request for Information, Advance Contract Award Notice, Directed Contract,
    Request for Supply Arrangement, RFP against a Supply Arrangement, Request for Standing Offer)
    are visible as bids. The first two usually cannot be bid on at all, and "against a Supply
    Arrangement" needs you to already hold that arrangement. *Conservative choice made* (show, do not
    hide); Phases 4-5 add the hard stops. *Owner:* list the supply arrangements / standing offers the
    company holds, and say whether RFIs and ACANs should be hidden outright.

28. **[PLATFORM]** **Closing times.** The feed publishes closing times in a fixed UTC-05:00 offset all year (its data
    dictionary says so explicitly: a "13:00" value in summer is 2 pm in Ottawa). That is how they are
    stored. A tender that has no closing time is refused. The deadline rules that use these times
    (Phases 5 and 8) should keep a safety margin; they are not built yet.

29. **[PLATFORM]** **Polite access to public data.** Only the official files at `canadabuys.canada.ca/opendata/pub/`
    are read (Open Government Licence - Canada): the host is fixed in code and cannot be changed by
    configuration. One request per `INGEST_MIN_REQUEST_INTERVAL_SECONDS` (5), conditional requests so
    an unchanged file costs a header, the open file about hourly at most (the feed itself refreshes
    about hourly). Scheduled ingestion is **off** (`INGEST_ENABLED=false`) until you turn it on.
    *Owner:* put a contact address or URL in `INGEST_USER_AGENT`, and tell me if you want a different
    interval. W25 (legal review of automated access and terms) is still yours.

30. **[PLATFORM]** **Kill switch and ingestion.** The scheduled ingestion stops while the kill switch is on, like the
    other jobs that reach outside the system. A manual run (`POST /api/ingestion/runs`, the CLI) still
    works: it is the operator's act, spends nothing, and cancellations matter most while things are
    paused. *Owner:* say if the kill switch should block manual runs too.

31. **[PLATFORM]** **What a change does to a bid already under way.** If the tender behind a bid that is past
    `discovered`, opted in for driving, or waiting on an approval or a job is **amended** (anything
    material: description, documents, closing time, category, notice type, status), **cancelled**,
    **closed**, **reopened** or **disappears** without explanation, unattended driving is switched
    **off** and an escalation (`tender_amended`, `tender_cancelled`, `tender_closed`,
    `tender_missing`) is opened for a human. Nothing is restarted automatically after you resolve it.
    A cancelled or closed tender (or one past its closing time) is also never driven, whatever else
    is true. Not done yet: an amendment does not by itself invalidate approvals already given on
    earlier drafts; re-running requirements and drafts against the amended documents belongs to
    Phases 5-6.

32. **[PLATFORM]** **Duplicates across sources.** One row per CanadaBuys reference number. The same solicitation
    published under different reference numbers (a MERX copy, a "Step 1 / Step 2" pair) is **not**
    merged, and a tender you upload by hand or through WhatsApp is **not** matched to its feed notice.
    Merging is guesswork that could hide a tender; I left it. *Owner:* say if you want matching by
    solicitation number.

33. **[PLATFORM]** **Tenders start being tracked when first seen open.** There is no backfill of tenders that opened
    and closed before the first run, and expired/cancelled notices for tenders never seen open are
    ignored. The per-fiscal-year status files are only read for tenders that disappeared from the
    open snapshot (at most every 6 hours), the current and the previous fiscal year.

34. **[PLATFORM]** **Language.** The feed has no reliable language field (a notice with an empty English description
    is not necessarily French-only). French-only detection, and sending those to the human queue,
    needs the documents and is done in Phase 4. Until then `description` is the English text, or the
    French text when there is no English.

35. **[PLATFORM]** **Legacy awards scrapers are off by default** (`AWARDS_SCRAPE_ENABLED=false`). They read CanadaBuys
    web pages with guessed selectors for price benchmarks the bidding flow no longer uses (pricing
    comes from your rate card, Phase 6). Previously they started with the scheduler. *Owner:* say if
    you want them removed altogether.

## Phase 4 (documents and classification)

36. **[PLATFORM]** **robots.txt: both hosts that carry tender documents tell generic clients to stay out. READ THIS
    ONE.** I read both files on 2026-11-30 and recorded them in `govbid/tests/fixtures/robots/`.
    `sscp2pspc.ssc-spc.gc.ca` says `User-agent: *` / `Disallow: /`. `canadabuys.canada.ca` says the
    same for generic clients (`User-agent: *` / `Disallow: /`) and also disallows its tender-notice
    pages for Google and Bing by name. What I did, most conservative first:
    * The document downloader **honours robots.txt** (a tested RFC 9309 matcher). With today's files that
      means **nothing is downloaded automatically**: each document is recorded as *blocked*, with the
      rule that blocked it, and the tender goes to the human queue with a link. A robots.txt that cannot
      be read also blocks. Notice pages (which are disallowed even for Google) are never fetched at all.
    * `DOCUMENT_FETCH_IGNORE_ROBOTS=true` lets the downloader proceed anyway. It is **your** decision,
      after the legal review (W25), and every fetch made under it is written to the audit log. I did not
      set it and it is off in every example file.
    * A person can always download a document themselves and upload it to the bid
      (`POST /api/bids/{id}/documents`, saying which blocked document it replaces); the tender is then
      prepared again. That path works today and is the one a robots-respecting operation would use.
    * **I broke the rule once, for fixtures:** `scripts/build_document_fixtures.py` (it refuses to run
      without a flag that says so) fetched 8 public attachments linked from the open-data feed (one turned out not
      to be needed and was deleted), plus the two robots.txt files, at 5 s intervals with the product's identifying User-Agent, to record real
      PDF / DOCX / XLSX / ZIP files as test fixtures. I also sent HEAD requests for 18 candidate files to
      choose small ones. Nothing else was fetched, and nothing from Ariba, MERX or SSC's portal.
    * **Phase 3 did not check robots.txt, and I should have.** The open-tender and status files under
      `canadabuys.canada.ca/opendata/pub/` fall under the same `Disallow: /` for a generic client. I
      treated them as the published machine interface of an Open Government Licence dataset (their
      whole purpose is to be downloaded, and the feed's own data dictionary describes them), and left
      ingestion as it was, but that is a judgement a lawyer, or the CanadaBuys team, should confirm.
      *Owner:* decide (a) whether the feed files are fair to fetch automatically, (b) whether you want
      document downloads on, and (c) whether to ask CanadaBuys for a sanctioned way (an API, an
      allow-listed User-Agent). Put a real contact address in `INGEST_USER_AGENT` either way.

37. **[PLATFORM]** **What "DIRECT" means, and what stops it.** DIRECT = the notice or its documents tell bidders to
    **email the bid to one stated address**. A tender is *eligible for the autonomous path* only if,
    as well: every listed document (and every archive member) was downloaded and read, the language is
    not French-only, the notice type is an ordinary **Request for Proposal** (information requests,
    advance award notices, supply arrangements, standing offers, invitations to qualify, directed
    contracts and notices that state no type are a person's), and it is in scope. The database refuses
    anything else being marked eligible, and refuses `autodrive` on a bid whose current classification
    is not eligible. Rules I chose where a wrong guess is costly:
    * a **negated** mention of a third-party platform ("we are NOT accepting bids via Ariba") still
      blocks DIRECT, because the notice may be about to offer both;
    * **two or more addresses**, an address from **OCR** text, post / courier / hand / fax mentioned as
      an alternative, or an instruction that is really about a site visit, enquiries or a contact line:
      none of these is DIRECT;
    * "**Bid Receiving Unit**" with no email address is classed CONNECT_BRU (that is the name you gave
      the class); with an email address it is an email to that unit, which is DIRECT. Real RCMP and
      NRC notices do that;
    * a tender that offers several channels, or contradicts itself, is **UNKNOWN**, not guessed;
    * a model may help only when the rules found no statement at all, may never answer DIRECT, and its
      quotation must be found verbatim in the tender (see 43).

    *Owner:* confirm. In particular: should standing offers or supply arrangements ever be bid on
    unattended, and is "one address" the right DIRECT condition for a notice that says "email A and B"
    (the system sends those to a person; it was 2 of the 40 blind-holdout tenders).

38. **[TENANT]** **Queue volume.** Every in-scope tender that is not eligible gets exactly one open item in the human
    queue, with the reason. Of the 925 notices in the feed on 2026-11-28 the rules put about 340 as
    ARIBA, ~80 as OTHER, ~14 as CONNECT_BRU and ~38 as DIRECT; ~450 are UNKNOWN (most state nothing
    about submission in the notice, the documents would say). Preparation is off until you turn on
    `PREPARE_ENABLED`, so none of this appears by itself, but when it does the queue is **hundreds of
    items**. That is what "everything else goes to a human" produces. Phase 5's hard stops (scope,
    value, clearance, deadline) and an owner interest filter will have to cut it down before a person
    reads it; until the frontend exists (Phase 9) the queue is `GET /api/escalations`. *Owner:* tell me
    which departments, categories or keywords you actually want to see.

39. **[PLATFORM]** **OCR.** Scanned pages are read with RapidOCR (models ship in the wheel, no system packages). I
    measured it: English is read well; **French accents are dropped** (`être` becomes `etre`). So OCR
    text is marked as OCR, matching ignores accents, and a DIRECT label **never rests on OCR text**
    (a misread address would send a bid to the wrong place). A scanned PDF with no OCR engine, or past
    `DOCUMENT_OCR_MAX_PAGES`, is recorded as unreadable and the tender goes to a person. The dependency
    is large (it brings OpenCV); say if you would rather run OCR as a separate service.

40. **[PLATFORM]** **Where documents are kept.** Originals are stored on local disk under `DOCUMENT_STORE_DIR`
    (content-addressed by SHA-256, checked on every read). W7 asks for object storage; swapping
    `govbid/documents/storage.py` for an S3-compatible store is a small, isolated change I left for the
    deployment phase. *Owner:* which provider, and whether tender documents may leave Canada (Q8).

41. **[PLATFORM]** **File types not read.** Old binary Word, Excel and PowerPoint files (`.doc`, `.xls`, `.ppt`), RTF
    and PowerPoint are recorded as *unsupported* with the reason, kept, and the tender goes to a person.
    Converting them needs LibreOffice. Also not read: encrypted PDFs and zips, and anything over
    `DOCUMENT_MAX_BYTES`. A text-layer PDF that is a two-column bilingual *form* can come out with its
    columns interleaved (a real Transport Canada RFP did); the rules then find no address and say
    UNKNOWN, which is the safe direction.

42. **[PLATFORM]** **The labels behind the precision/recall report are one reader's.** I labelled 45 development
    tenders and 40 blind-holdout tenders by reading each notice (`classification_labels.json`,
    `holdout_labels.json`). They have not been checked by you. *Owner:* spot-check a dozen, and if you
    have tenders you know the true submission method of, send them: they are the best test I could get.

43. **[PLATFORM]** **The model stage is off and has never run.** `CLASSIFY_LLM_ENABLED=false`, no model or key is
    configured, and budgets are 0, so nothing has been sent to a model. It is tested with a scripted
    model only. When on, it sees only the submission sentences of a tender, has no tools, answers through
    a typed result, can say ARIBA / CONNECT_BRU / OTHER / UNKNOWN but never DIRECT, and a quotation that
    is not found word for word in the tender voids the answer.

44. **[PLATFORM]** **People and the system.** A person's classification (with a reason) stands only while the tender
    and its documents are unchanged; after an amendment or a new document the rules run again and a
    person must confirm again. It can never make a tender eligible past a blocker. A person who uploads
    a document in place of a blocked one resolves it. The system closes only the queue items **it**
    raised, and only when the reason for them has gone; a person's items are never closed for them.
    A tender that stops being eligible has `autodrive` switched off.

## Phase 5 (requirements and bid / no-bid)

45. **[TENANT]** **The hard stops, as built.** These are code (`govbid/bidding/hardstops.py`), run before any model is
    asked, and nothing a model says can undo them. NO_BID (a reason that more information will not change):
    construction-only notices; a tender that is not open or whose closing time has passed; **any stated
    security requirement (your decision: clearance-gated tenders are excluded, whatever the company holds)**;
    a closing time less than **72 hours** away (`BID_MIN_HOURS_TO_CLOSE`, my number: say if it should differ);
    a stated value above the unattended cap, **when a cap is set** (cap 0 means nothing is unattended, so
    the final approval gate in Phase 7 decides and this stop does not apply); a set-aside the company is
    *verified* not to qualify for; a required ISO or Controlled Goods registration the company is verified not
    to hold. NEEDS_INPUT (a person must supply or settle something): scope undecided, no closing time,
    a document that was not read, a value not stated while a cap is set, and any set-aside or certification
    the company cannot *verifiably* claim. PROCEED only when none apply.
    *Owner:* confirm the 72 hours and the exclusion list; tell me which certifications beyond ISO and
    Controlled Goods should count.

46. **[TENANT]** **No company fact is verified yet, so every tender that needs one is NEEDS_INPUT.** A company claim
    counts only if it is verified and unexpired (your rule). Today there is one `company_profile` row, it
    is unverified, and it holds only the legal name. The full per-fact knowledge base (verified / source /
    expiry per certification, person and past project) is Phase 6; until then `company_profile.verified`
    and its `certifications` list are the only interface, and a person can set them. A conditional
    set-aside notice ("if two or more Indigenous businesses submit a bid, the procurement is set aside")
    is also a question until the company's status is verified: it is a risk, not a bar, once it is.
    *Owner:* state whether the company is an Indigenous business under PSIB and which certifications
    it holds, so they can be verified and recorded.

47. **[OBSOLETE]** **What this does to the real feed.** I ran the hard stops over the 725 tenders open on 2026-11-30:
    131 NO_BID (98 close within 72 hours, 38 state a security requirement), 594 NEEDS_INPUT, **0 PROCEED**.
    Every one is at least NEEDS_INPUT because their documents are *not read* (downloads are blocked by
    robots.txt, OPEN_QUESTIONS 36), so no tender reaches a model until you decide how documents are
    obtained. Also 38 set-aside questions and 9 notices whose own text both says and denies a security
    requirement (a person reads those).

48. **[PLATFORM]** **Requirements: what is extracted and how.** By rules, free, for every prepared tender: numbered
    mandatory (M) and rated (R) criteria with their points, plus clearances, certifications, forms,
    insurance and bid validity, each stored with the document, page and verbatim words. The model stage
    (`REQUIREMENTS_LLM_ENABLED`, off, never run against a real model) finds the unnumbered ones: no tools,
    typed answer, every item must quote its window word for word, a run with any unverifiable item or a
    failure is recorded INCOMPLETE. Not done: the deadline is read from the notice, not extracted as a
    requirement; the stage machine's existing DecomposerAgent still writes its own rows (origin `agent`),
    so a bid can have rows from both until Phase 6 makes drafting consume one set. Wiring the model stage
    into the stage machine is left for Phase 6, where drafting needs it.

49. **[TENANT]** **A person settles scope.** `POST /api/bids/{id}/scope` records in or out of scope with a reason.
    It lasts until the notice is amended (the feed then re-derives scope and a person decides again).
    Construction mixed with other categories, or a notice with no category, stays a question until then.

50. **[PLATFORM]** **The value is a weak signal.** The feed has no estimated value; the system reads the highest dollar
    amount in a sentence about value, estimate, budget or ceiling. That can be wrong in both directions
    (a unit price is ignored below $1,000; a ceiling can be a different contract's). It matters only once
    you set an unattended cap.

51. **[PLATFORM]** **No override of a hard stop.** If a person disagrees with a NO_BID, today they bid outside the
    system or change the facts it rests on (scope, the company's verified record, a controls value). I did
    not build "override with a reason" because a stop that can be clicked away is not a stop. *Owner:* say if
    you want one, and for which stops.

52. **[OBSOLETE]** **The qualification model's recommendation** (go / no-go and score) is now kept on the bid
    (`go_no_go`, `qualification_score`) when it runs; the approval is still the person's, and a hard-stop
    NO_BID sets `go_no_go` to false without any model.

## Phase 6 (knowledge base, drafting, pricing)

53. **[TENANT]** **The knowledge base is empty, on purpose, and only you can fill it.** Every company claim a draft may
    make lives in `kb_facts` (certification, registration, status, personnel, past performance,
    capability, insurance, corporate) and every price in `rate_card`. A record is created unverified; **a
    person verifies it, naming a source** (a certificate number, a registry extract), and the record is
    then usable until its expiry date. Editing what a verified record says un-verifies it (a database
    trigger); a retired record is not usable and is not re-verified by restoring it. The old
    `company_profile`, `templates` and past-performance seed rows (the "Myra AI Inc." data) are NOT read by
    drafts and were not migrated: I could not tell which were true. *Owner, to get a first draft out of
    the system:* through `POST /api/kb/facts` and `/api/kb/rates` (the web screen is Phase 9) enter and verify
    at least: the legal name and business number; each certification and registration the company
    really holds; whether the company is an Indigenous business under PSIB (a `status` record keyed
    `indigenous_business` with `{"value": true|false}`); a `certifications_complete` status record when the
    list is complete (that is what lets "not held" count, OPEN_QUESTIONS 46); key personnel; past projects
    you can evidence; and every rate you will price from.

54. **[PLATFORM]** **How a draft may state a company fact.** Only by citing it, `[[fact:<id>]]`, and the system writes the
    fact's own statement in its place (a writer cannot reword a claim). Citing a fact that is not verified,
    sourced and unexpired refuses the whole save. What a writer writes *around* citations is prose, and a
    prose sentence that claims something about the company without a citation (a number the tender does
    not state, a credential, years or past projects, "our team of ...") is recorded as a blocking
    `unsupported_claim`; `[NEEDS INPUT: ...]` is an explicit blocking gap. **The prose check is a
    backstop, not a proof**: a claim worded to avoid every pattern ("Our firm is based in Ottawa") is not
    caught. The guarantee is that facts reach a draft only through verified records; the review gate is where
    a person reads the rest. It also flags legitimate prose that restates figures the tender does not
    contain; the writer's prompt says so.

55. **[PLATFORM]** **A draft with a gap stops before review.** A section with open issues stays a draft (the database
    refuses `review` or `final` on a blocking section). Before a person is asked to approve a draft, and again
    before the final review gate, the system checks: at least one section; nothing blocking; every cited fact
    still verified, unexpired and **unchanged since it was cited**; the tender's page limit (about 400 words a
    page; the smallest limit the tender states, over the whole draft, not per section); and a price. If not,
    the bid is BLOCKED and one queue item (`draft_needs_input`) lists what is missing; it closes itself when
    the draft is complete. A person completes a draft by verifying facts or editing a section
    (`PUT /api/bids/{id}/sections/{n}`, under the same rules as an agent).

56. **[TENANT]** **Prices.** Built only from verified, unexpired rate-card entries. The pricing agent (or a person) picks
    the entry and the quantity; **the rate is copied from the card and the extended amount is computed to the
    cent, never typed** (the tool and the API have no rate field). No usable entry means no price, a stored
    `needs_input` result, and a `pricing_input` queue item. There is no benchmark, markup, margin,
    contingency or tax on this path: GST/HST is not added and currency is CAD only. The old benchmark
    library (`pricing_service`, `COST_MULTIPLIER`, three read-only analysis tools) is no longer reachable by
    the pricing agent; the award-intelligence agent and the copilot can still read benchmarks. *Owner:* say if
    you want that library deleted. The price is part of what the review approval covers, so changing it makes
    an earlier approval stale.

57. **[TENANT]** **Language.** Drafts are written in English. A French-only tender is already sent to a person
    (OPEN_QUESTIONS 34, 37); for a bilingual tender I assume an English response is acceptable because the
    notices say documents may be submitted in either official language.

58. **[PLATFORM]** **Not run against a real model.** The writer and pricing agents have only run against a scripted model.
    Whether a real model follows the citation and NEEDS INPUT discipline, and how often the prose check blocks
    harmless sentences, is unknown until you run one under a budget.

59. **[TENANT]** **One person verifies what they created.** There is a single admin, so nothing stops the person who
    entered a fact from verifying it. Say if you want a second person for certifications, or for anything
    above a value.

60. **[TENANT]** **Expiry is checked, not announced.** An expired fact or rate stops being usable and blocks drafts that
    cite it; nothing yet warns you a week before. That arrives with notifications (Phase 8).

## Phase 7 (assembly and submission)

61. **[PLATFORM]** **Only email is ever automated. Nothing signs in anywhere.** There are three adapters and no more:
    `email` (SMTP to the one address a DIRECT tender names), `manual` (the finished package is handed to a
    person, who submits it themselves and then confirms with the reference they were given) and the
    dry-run rehearsal. There is no adapter for SAP Ariba, Canada Post Connect/epost or any other portal, no
    browser automation anywhere in the code (a test fails the build if one is imported), and a third-party
    tender (ARIBA, CONNECT_BRU, OTHER, UNKNOWN), a tender with a missing document, a French-only tender and
    one that names no or several addresses all take the manual route. The owner decision "autonomous
    submission channels: none" is the default: no channel is listed in `autonomous_channels`.

62. **[PLATFORM]** **"Sent" means the sending mail server accepted it.** It does not mean the buyer has it. The receipt says
    so in words. A send whose outcome cannot be known (the connection died while the message was being handed
    over) is recorded as `unknown`, a person is told, and it is **never retried by the system**: the bid keeps
    its single live slot (a unique index) until a person checks the sending mailbox and either confirms it was
    sent (with a reference) or cancels it. Buyers' automatic acknowledgements are not read yet (Phase 8).

63. **[PLATFORM]** **Dry-run is a rehearsal, not a gate.** With dry-run on (the default), approving the final gate records
    the exact email that would have gone (kept as evidence), sends nothing, leaves the bid at READY and spends
    the approval. Turning dry-run off and reaching READY again asks for a NEW approval, because the mode, the
    address and the package are part of what an approver signs; an approval given for a rehearsal can never
    become a real send, even if dry-run is switched off a moment later. A rehearsal also switches unattended
    driving off for that bid so it is not asked again forever.

64. **[PLATFORM]** **What the package is.** A proposal PDF made from the FINAL sections (a person approving the review gate is
    what makes clean sections final), a price PDF made from the price built from the verified rate card, and
    whatever forms or supporting files a person uploads. The system **never fills in or signs a tender form**:
    the attestations on them (integrity declaration, certifications) are the company's to make. A mandatory
    form with no file and no reason it does not apply blocks the package. A compliance matrix is **not**
    included: it would assert compliance on the strength of the model's checklist, which a person approved as
    a check, not as a statement to the buyer; if a tender asks for one, supply it as a form. The old
    `assembly_service` (Word and Excel, the placeholder company name, review-status sections) is no longer
    used by the pipeline. *Owner:* say if you want it deleted.

65. **[TENANT]** **The company's legal name** comes only from a verified knowledge-base fact of kind `corporate` with key
    `legal_name` whose `data` is `{"value": "Ray's G-contracting Service Corp."}` (or the exact legal name).
    Without one the package is blocked; the old seeded company profile is never read. *Owner:* enter and
    verify it (53).

66. **[PLATFORM]** **Limits.** A bid is checked against: a message of at most `SUBMISSION_MAX_MESSAGE_MB` (default 10, counted
    after encoding), a file of at most `SUBMISSION_MAX_FILE_MB` (8), the tender's own stated size limit if the
    parser finds one (the smaller wins, applied to the message and to every file), the tender's page limit
    against the REAL page count of the proposal PDF, file names of letters, digits, dot, dash and underscore,
    each file really being what its extension says, PDFs that open and are not encrypted, no macros, and a
    format the tender insists on (Word, Excel) that the package lacks. The tender's size and format sentences
    are read by regex, conservatively; what it cannot read, a person still sees in the approval. 10 MB is my
    assumption about what a government mail gateway accepts, not a verified number.

67. **[TENANT]** **Unattended release exists and is off.** How I read the brief: "an adapter may send only if its channel is
    enabled AND the bid value is under the cap; otherwise it stops at a final approval gate" decides whether a bid
    may go WITHOUT a person. At the final gate a person's approval releases an email send (still held back by
    dry-run, which is on by default, by the kill switch and by every re-check at send time). If you meant that
    even an approved bid must then be sent by hand, say so: setting `SMTP_HOST` empty already has that effect
    (live mode refuses to ask for approval, and the manual channel and the package download remain). Unattended
    release needs ALL of: the kill switch off, dry-run off, the channel in
    `autonomous_channels`, `unattended_value_cap` above 0, the bid's value known and at or below it (the largest
    of the price, the notice's estimated value and any amount the tender states), the bid opted in to
    unattended driving, eligible for the autonomous path, with nothing open in the human queue, **and the
    address on a Government of Canada domain (`.gc.ca` or `.canada.ca`)**: the address comes from the tender's
    own words, so with no person at the gate it must at least be a federal one (any other address simply
    waits for a person). The decision
    is then recorded as an approval by the actor `policy:unattended-release`, and the **database refuses** such an
    approval unless the owner's settings allow it at that moment; the worker re-checks everything again when it
    sends, and the database re-checks the owner's limits again when the attempt is recorded. With your
    defaults (no channel, cap 0) nothing can ever go without a person. I recommend leaving it
    off until a real send to your own mailbox has been seen working. Note that with a cap set, a tender worth
    more than the cap is already a hard stop (Phase 5, 45).

68. **[PLATFORM]** **Timing.** A bid is not sent in the last `SUBMISSION_MIN_MINUTES_BEFORE_CLOSE` minutes (default 15) before
    the earlier of the tender's two closing times, and a tender with no known closing time is never sent.
    Closing times in the feed use a fixed UTC-05:00 (Phase 3), so a bid sent close to a closing hour in a
    summer time zone may be an hour tighter than it looks.

69. **[TENANT]** **The sender and the copy.** Mail goes From the address in `SUBMISSION_FROM` (the company's own bid
    mailbox; setting up SPF/DKIM for it is yours), over STARTTLS or SSL, never unencrypted to any host but this
    machine. `SUBMISSION_COPY_TO` (optional) receives a copy of every sent bid. The buyer is told to reply to
    that mailbox. The destination is always the one address the classifier quoted from the tender, and the
    approval is void if a new classification names another.

70. **[PLATFORM]** **Uploads are untrusted but not scanned.** A person's files are accepted only if their bytes are a PDF, a
    .docx or .xlsx without macros, a PNG or a JPEG; names are rewritten; size is capped. There is no malware
    scan. For a single-operator system that uploads its own forms I judged that enough; say if not.

71. **[PLATFORM]** **[U] No real send has ever been made.** The email adapter has only talked to a SMTP server this machine
    started on 127.0.0.1. Real providers differ (authentication, size limits, DKIM alignment, rate limits).
    The first live test should be addressed to your own mailbox, with dry-run off and one bid, watched.

## Phase 8 (deadlines, notifications, tracking)

72. **[TENANT]** **What leaves the system, and when.** Every alert is written to an in-app inbox first and always. It ALSO
    goes out by email and/or WhatsApp only if ALL of these hold: a recipient is set (`NOTIFY_EMAIL_TO`,
    `NOTIFY_WHATSAPP_TO`; the number must also be on `WHATSAPP_ALLOWED_SENDERS`), dry-run is off, the kill switch
    is off, and the alert is at least `NOTIFY_EXTERNAL_MIN_SEVERITY` (default `attention`; levels are info <
    attention < urgent). With dry-run on (your default) the message that WOULD have gone is kept and nothing is
    sent. Recipients come from settings only, never from a tender or a model. At most
    `NOTIFY_MAX_EXTERNAL_PER_DAY` (20) ordinary alerts per channel per 24 hours go out; urgent ones are not held
    to that, because you must not miss them, but a source that keeps producing them is still bounded at 5 times
    the cap. An alert is never sent outside once it is older than `NOTIFY_MAX_AGE_HOURS` (24), or once it is
    out of date (a closing-time warning after the closing time, an item since resolved, an approval since
    decided): when the kill switch or a setup problem holds alerts back, they are not flushed out later as news.
    A setup problem (no SMTP host, a bad address, a number off the allowlist) makes the alert WAIT and says why;
    fixing it within 24 hours sends it. When you switch dry-run off, alerts that were only rehearsed, or were
    raised before a recipient was set, are queued if they are still within those 24 hours and still current.
    Say if you want a different split or window.

73. **[PLATFORM]** **WhatsApp only works inside Meta's 24-hour window.** Meta delivers free-form text to a number only within
    24 hours of the recipient's last message to the business number; outside that window it refuses, and a
    proactive alert needs a pre-approved message TEMPLATE. I did not build templates: registering one is yours
    to do in the Meta console, and I will not guess its parameters. So a WhatsApp alert outside the window is
    refused by Meta, recorded as such (with Meta's own words), tried again twice more, and then marked failed;
    the inbox and email still have it. **Decision for you:** register a template (then I wire it) or rely on
    email for alerts. [U] Nothing has ever been sent through the real WhatsApp API.

74. **[PLATFORM]** **A lost alert versus a repeated one.** If the connection dies WHILE an alert is being handed over, or
    WhatsApp answers with a server error (5xx, which does not say whether it took the message), I mark it
    `unknown` and never send it again (the same rule as a bid). For an alert a duplicate would be harmless and a
    lost one could matter, so there is a real trade-off; I kept "never twice" for consistency, and because every
    urgent alert goes to every configured channel and to the inbox. A refusal BEFORE the message was accepted
    (cannot connect, refused address, a 4xx) is retried after 1, 5 and 30 minutes, up to 3 attempts. The daily
    cap is soft by up to the number of workers running at once (they count, then send).

75. **[PLATFORM]** **The reminder ladder is my numbers.** A bid in progress (one you said yes to, not yet submitted) raises one
    reminder when its closing time first falls inside each of 168, 72, 24, 4 and 1 hours (`DEADLINE_REMINDER_HOURS`).
    Only the tightest threshold already passed fires. Severity is by time (24 h or less urgent, 72 h or less
    attention, otherwise info), one step higher if the bid is waiting on a decision only you can make. I did not
    estimate how long a stage "should" take: that would be an invented number. A moved closing time starts the
    ladder again. Note Phase 5's hard stop already refuses tenders closing within 72 hours.

76. **[TENANT]** **Times are shown in UTC.** The feed's closing times use a fixed UTC-05:00 all year (28), and I do not know
    your time zone, so alerts say "closes in 3 h 10 min (2026-12-02 17:00 UTC)". Say if you want another zone.

77. **[PLATFORM]** **After submission I record facts and never verdicts.** Only a person can record acknowledged, shortlisted,
    won, lost, withdrawn, or a note (the database refuses any other source), and a win or a loss needs a
    reference or a note saying what they saw. The system records only two facts, once each: the feed reports the
    tender cancelled, and a published award notice names this solicitation. An award notice is matched by
    solicitation number ignoring case, spaces and punctuation, and compared with your verified legal name by
    spelling only (case, punctuation and "Inc./Corp./Ltd." ignored). "The vendor's name differs" does NOT mean
    you lost (spelling, joint ventures). Award notices only exist if `AWARDS_SCRAPE_ENABLED` is on, they lag
    publication by weeks, and the award scrapers have never been checked against the live site [U].

78. **[TENANT]** **I do not read the buyer's replies.** Reading acknowledgements means a mailbox login (IMAP) and parsing
    mail from third parties, which is untrusted input. Instead: a bid sent by email with no response recorded after
    `ACK_EXPECTED_HOURS` (24) is raised (urgently while the tender is still open, so there is time to send it
    again by hand), and a submitted bid with no outcome `OUTCOME_FOLLOWUP_DAYS` (30) after closing is raised once.
    You record what you find. If you want reading automated, give me a dedicated mailbox and decide how much to
    trust it; I would only ever let it SUGGEST an acknowledgement for you to confirm.

79. **[PLATFORM]** **The AwardIntelAgent is advisory and on demand.** It runs only when you ask (`POST /api/bids/{id}/intel`)
    for a bid that has been submitted, as a queued job, through the normal agent loop (kill switch and budgets
    checked before every model call, every call audited). It is read-only, is given the title, department, NAICS
    code and solicitation number but never tender text, and can only finish by submitting a validated package
    (dated, with low-sample benchmarks flagged); anything else stores nothing. Nothing in drafting, pricing,
    bid / no-bid, assembly or submission reads it (a test searches the code for that). It needs `LLM_MODEL`,
    `ANTHROPIC_API_KEY` and a non-zero budget. [U] No real model has ever run it, and its figures are only as good
    as the awards table.

80. **[OBSOLETE]** **First sweep after an upgrade announces what is already open.** Every currently open item in the human
    queue and every pending approval is announced once. In the inbox that is a burst; externally the daily cap
    and the 24-hour age limit contain it. Alerts are never deleted or archived by the system, and outcomes
    cannot be deleted (a bid with outcomes cannot be deleted from the database). Each sweep asks the database
    which alerts it already has in one query, so a long history costs little, but a bid with no outcome after
    30 days is announced once, not repeatedly.

81. **[PLATFORM]** **The sweep runs in the worker.** Alerts and deliveries happen only where a worker runs (a separate
    `python -m govbid.orchestrator.worker`, or the API with `WORKER_ENABLED`). With no worker nothing is watched.

82. **[PLATFORM]** **[U] Nothing has ever reached a real inbox or phone.** Alert email has only gone to the loopback SMTP server
    and WhatsApp only to a local HTTP stand-in for Meta. The first live test should be `POST /api/notifications/test`
    to your own address with dry-run off.

83. **[PLATFORM]** **What the database enforces, and what it cannot.** The database refuses to start sending an alert while
    dry-run or the kill switch is on, refuses to let a final delivery change, refuses to rewrite an alert, and
    refuses any outcome that is not a person's word for a verdict or response, or that is for a bid not
    submitted. It cannot know WHICH person wrote a row: `recorded_by` is text the API fills in from the
    session. A person's recorded verdict outranks a fact the system found, whatever the dates. Operator entries
    have no duplicate protection: pressing the button twice records twice (both are on the record).

84. **[PLATFORM]** **A crashed advisory job.** An intelligence run that crashes three times finishes as "failed" on its job
    without raising anything in the human queue (it is advice, not work a bid waits on). One narrow exception
    remains: if a worker DIES three times while running one, the queue's generic "job lease expired" item is
    raised for the bid.

## Phase 9 (the web app)

85. **[OBSOLETE]** **Session transport (answers Q18).** The browser keeps the session token in `sessionStorage`: it survives a
    reload of the tab but not closing it, and it is never written to `localStorage` or put in a URL. I chose it over an
    HttpOnly cookie because a cookie would need CSRF protection and a backend change to the session model, and
    I did not want to alter the security core in a UI phase. The honest trade-off: a cookie cannot be read by
    injected script and this can, so the app sets a strict Content-Security-Policy (own scripts and own origin
    only, no framing) and every value from the API is rendered as text, never as HTML. Sessions last 12 hours
    with no refresh. *Owner:* say if you want the cookie design (it is a Phase 10 job).

86. **[PLATFORM]** **What I removed from the prototype, and why.** The prototype was 100% mock data. I removed, because the
    backend has nothing behind them and showing them would mislead: the "win score" ring (a made-up number; the
    real value is the qualification model's recommendation, often empty); drag-and-drop between stages (a bid
    moves only through an approval gate, so dragging suggested a shortcut that does not exist); the Analytics,
    Contracts and Documents pages (documents now live inside each bid); the "AI strategy" preferences and the
    auto-qualify / auto-submit / email-digest toggles (nothing read them: STATUS_REPORT section 4); and the
    Vercel Analytics script (it sent usage data to a third party from a tool that handles tender work; see Q8).
    *Owner:* say if you want any back; each needs a backend first.

87. **[PLATFORM]** **The web app proxies the API.** The browser talks only to the web app's own address; Next forwards
    `/api/...` to `API_BASE_URL` (default `http://127.0.0.1:8000`). So there is no cross-origin traffic and the
    API's CORS setting is not used. Deploying the web app means setting `API_BASE_URL`.

88. **[PLATFORM]** **CSP still allows inline scripts.** Next's own bootstrap needs `'unsafe-inline'` for scripts. That weakens
    the policy against injected inline script; the real defence is that nothing from the API is ever rendered as
    HTML (a review checked this). A per-request nonce policy is a Phase 10 item.

89. **[PLATFORM]** **The local dev stack is synthetic.** `python scripts/dev_stack.py` starts an embedded PostgreSQL under
    `.devdata/`, migrates, seeds ten tenders titled "[DEMO] ..." (source `demo`) built through the product's own
    code, and serves the API on :8000 with the account `dev@example.test` and a password that is printed and
    public. It refuses to run if `DATABASE_URL` is set. It leaves the safe defaults alone (dry-run on, budgets 0).
    It must never be used for a deployment.

90. **[PLATFORM]** **No second role, no mobile-first design.** There is one admin. The layout is built for a desktop browser;
    a phone gets a simple menu but the tables are wide. Say if you will really use it on a phone.

91. **[PLATFORM]** **[U] Only a Chromium browser was driven, by me, and no assistive technology was used.** The components use
    labelled inputs, headings, landmarks, `aria-current` and words (not only colour) for every state, and a
    keyboard skip link, but I have not run a screen reader or an automated audit, and there is no committed
    end-to-end suite: the committed tests are unit and component tests with the HTTP boundary faked.

92. **[PLATFORM]** **Saving a draft section does not check its version.** The backend's `PUT /sections/{n}` has no
    "expected version", so if a drafting job (or a second browser tab) saves a section while you are editing it, your
    save replaces theirs. The screen keeps your text, tells you a newer version arrived, and says that saving replaces
    it, but it cannot prevent it. A real check needs an `expected_version` field in the API (Phase 10).

93. **[PLATFORM]** **"Mark all as read" is global.** The server marks every unread alert, not just the ones a filter shows. The
    screen asks first when a filter is on, and says so.

94. **[PLATFORM]** **Resolving an item in the human queue can restart work.** The server re-queues a bid that is opted in to
    automatic running when you mark one of its items dealt with. The screen now says so before you do it. It still
    stops at every approval you must give.

## Phase 9M (multi-tenancy)

Every item below is **PLATFORM** unless it says otherwise: these are decisions about how the service treats its
businesses, so the owner decides once. Each was checked against the code when it was written.

95. **[PLATFORM] Two businesses on the same tender.** **DECIDED (Phase 10): unattended release is disabled
    platform-wide.** It is a platform switch (`platform_controls.unattended_release_enabled`, OFF by default,
    changed only by platform staff and recorded in the platform's audit log) that no business setting can
    override: the plan refuses first on it (`submission/plan.py`), and the database refuses a policy release while
    it is off (`policy_release_allowed`, migration 020). Because every bid then needs a person, a held bid says
    nothing about anyone else: the business sees the same "platform policy: a person releases this bid" with or
    without an overlap (`test_tenancy_policy.py` proves the words are identical). The overlap is still recorded in
    `tender_bid_registry` (platform-only) and in the platform's audit log, and is still checked when the switch is
    turned back on. *Still open:* the registry matches on the solicitation or reference number only, so a tender
    published under two numbers is not detected (see 32); and the owner should take legal advice before ever
    turning unattended release on.

96. **[PLATFORM] A suspended business.** Suspension stops its jobs, sends and logins for the business, and the
    effective kill switch is tenant OR platform OR suspended. A suspended business's users get a 403 ("This
    business is not active (suspended or closed)") rather than a login failure; its data is kept. A suspended
    business gives platform staff no support access either (a grant works only for an active business).
    *Owner:* confirm that its users should be told, how long a suspension may last, and who reinstates.

97. **[PLATFORM] Closing a business and deleting its data.** **DECIDED and built (Phase 10).** A business can
    export everything it owns at any time (owner, Settings, Export; no secrets, nothing of anyone else's).
    Platform staff *close* it (`POST /api/platform/tenants/{id}/terminate`, with a reason and the name of the person
    who confirmed it has its export): its sessions and support grants end at once and it is halted exactly like a
    suspended business. The data is kept, unreadable, for the **retention period, a platform setting (30 days by
    default, 1 to 3650), fixed when the business is closed** so a later change never moves anyone's date. Until the
    date a closed business can be reinstated. Then a daily sweep (or staff, on the day) *deletes it for good*:
    one database function that refuses to run early, to a business that is not closed, or twice, deletes every row
    carrying the business's id (found from the catalogue, so a table added later is covered; embeddings are in those
    rows) and checks that none is left, all or nothing. **The stored files under `tenants/<id>/` are removed only after
    that has committed**, and if removing them fails the next sweep removes the leftovers.
    It leaves one record, on the business's row and in the platform's audit log: when, by whom, row counts per
    table, the file count and the tip of the business's audit chain, never any content. Proved in
    `test_tenancy_lifecycle.py` (a real populated business and one beside it that must not change).
    *Open for the owner and a lawyer:* (a) **the 30 days and what a contract says about it**; (b) **backups**: deletion
    is from the live database and the live store, and a backup taken before it still holds the business until that
    backup is rotated out, so backup retention must be no longer than the promise you make (see 112);
    (c) the business's name stays on its row (it is a business name, not a person's, but say if it should be
    blanked); (d) a closed business's owner cannot sign in to export, so the export must be taken before closing
    (the close form asks who confirmed it); an after-the-fact export is not built.

98. **[PLATFORM] WhatsApp.** **DECIDED (Phase 10): WhatsApp is disabled for businesses; alerts go by email and
    the in-app inbox only.** It is a platform switch (`platform_controls.whatsapp_enabled`, OFF by default). While
    it is off a business cannot register a number or enable the channel (the API says so), no number routes
    (`tenant_for_whatsapp` returns nothing, even for a number verified earlier), alerts are never sent by WhatsApp,
    and the business's screens show no WhatsApp fields. The earlier machinery (a business requests a number, staff
    verify it, a number belongs to one business) is built and tested for the day the switch is turned on, and its
    leak of "that number is claimed" (one bit) remains. *Owner:* if WhatsApp is ever turned on, decide how staff
    verify a number (a code sent to it is the obvious way).

99. **[PLATFORM] One email address, one business.** A person's email is unique across the platform, so a
    consultant working for two businesses needs two addresses. I chose this because login needs no business
    picker and a login cannot reveal which businesses exist. *Owner:* decide whether to allow one person in
    several businesses.

100. **[PLATFORM] Isolation rests on the database role and the per-transaction setting.** Row-level security
     reads `app.tenant_id`, which the application sets per transaction from the session or job and never from a
     client value. The application role cannot bypass row security and owns nothing. An attacker who could run
     arbitrary SQL as that role could set `app.tenant_id` himself. **Phase 10 turned the assumption into checks**
     (`test_no_dynamic_sql.py`): (1) every place the code passes non-literal text to the database as SQL (72 call
     sites, 62 functions) was read by an independent reviewer, found to interpolate only code constants and fixed
     allowlists with every value bound, and is listed in `tests/dynamic_sql_reviewed.json`, so a new one fails the
     build until someone reviews it; (2) nothing outside `db/` may mention the scope settings, `set_config`, `SET
     ROLE`; (3) no agent tool or route is a generic query, and any tool field that picks a table or column is a fixed
     list of choices; (4) SQL-injection payloads go into every field of every agent tool and every query parameter of
     every read route, and afterwards the schema, the businesses' status, the audit trail, the role and the policies
     are intact and another business's data is still invisible. **This is strong evidence, not a proof**: a path no
     test names and no reviewer saw is still possible. *Owner:* if arbitrary SQL by a tenant is a threat you want
     covered by construction, the next step is a separate database or schema per business, a different design.

101. **[PLATFORM] Volume and sequence side channels.** Row counts, identifier sequences and query timing are
     shared by every business in the database. I did not try to hide them. Identifiers are random UUIDs, so a
     business cannot count another's rows from them, but a very noisy neighbour could slow others (no per-tenant
     rate limit on the database). *Owner:* accept, or ask for per-tenant quotas.

102. **[PLATFORM] Documents stored before tenancy are not moved on disk.** **DECIDED (Phase 10): no move is
     needed, because production starts from a fresh database.** Files live under `shared/ab/cd/<sha>` and
     `tenants/<id>/ab/cd/<sha>`; migration 019 changes database rows only. **Migration 019 has not been run on a
     copy of a real populated database** (only on a hand-built legacy database and on the development database
     after a backup); that is recorded in PRODUCTION_READINESS.md. If it is ever run on real data, the old files
     must first be moved: reads fail closed ("stored document is missing") and the tender goes to a person.

103. **[PLATFORM] The platform's own budget ceiling defaults to 0.** `platform_controls.daily_token_ceiling` and
     `daily_spend_ceiling_usd` are 0, and every model call must pass both the business's own budget and the
     platform's ceiling over all businesses together (`platform_budget_refusal`), so no business can spend until
     the operator raises the ceiling as well as the business's own budget. The test fixtures raise it; nothing
     else does.

104. **[PLATFORM] One platform Anthropic key serves every business** (owner default: platform key, metered per
     tenant). Usage is recorded per tenant and no prompt, cache key or stored output mixes tenants, but the
     provider sees all traffic under one account, and one business's burst can exhaust the platform's rate
     limit with the provider. *Owner:* confirm, or ask for a key per business.

105. **[PLATFORM] Pre-existing private data became tenant number one's.** The migration gives the single
     operator's data to the first tenant, including tenders it uploaded by hand (they become that tenant's private
     tenders, not shared ones), every document it uploaded and everything unpacked from one, and anything
     worked out over a public tender that carries such a document (requirements, extractions, classification,
     preparation, because they quote it); the shared pipeline makes the shared copy again from the public
     documents alone, so such a tender may need preparing again. It also gets the audit history. Tenant one's name is taken from its verified `legal_name`
     fact when there is one. *Owner:* check that the migrated name and owner are what you want before adding
     others.

106. **[PLATFORM] Support grants.** **DECIDED and built (Phase 10): owner-granted, read-only, 72 hours at most,
     revocable at any time, every view logged to both audit logs.** Only a business's owner can give or revoke a
     grant (an approver gets 403). The 72 hours is a database constraint on every new grant as well as the
     configured limit (a setting above 72 is refused at start-up). The support routes have no write method at all.
     Every staff view writes to the business's own audit trail (which the owner can read, naming the staff
     member) and to the platform's. A grant gives nothing for a business that is suspended or closed, and closing a
     business revokes the grants it gave. A single staff member is enough on the platform's side; there is no
     second approver. *Owner:* decide whether a second staff approval is required.

107. **[PLATFORM] A second factor is required of the people who can do the most (built in Phase 11); a forced
     first-login password change is not.** See 117 for how the second factor works and what it does not cover. The
     platform admin or a business owner still sets a new user's password and nothing makes the user change it at
     first login. Strength is checked when it is set. *Owner:* decide whether to force a change at first sign-in.

108. **[PLATFORM] Who may do what.** **DECIDED and built (Phase 10): the final send gate needs the owner, or a
     person the owner gave the release permission to by name.** Owner: everything, including users, settings,
     channels, controls, fact and rate verification and support grants, and releasing a bid. Approver: everything a
     viewer can, plus decide the earlier approval gates, reject any gate, and edit drafts, facts and rates, but not
     verify them or change controls, settings, channels or users, **and not release a bid unless the owner ticked
     "may release" for that person** (`users.can_release`; checked when the approval is made, so taking it away
     takes effect at once even in a signed-in session; only owners and approvers can hold it, and demoting someone
     to viewer removes it). Viewer: read only. The screens hide what a role cannot do (the final gate shows an
     approver why they cannot approve it and still lets them reject it); the server enforces it. No approver
     starts with the permission.

## Phase 10 (hardening, delivery, operations)

Every item is **PLATFORM**. Each was checked against the code when it was written.

109. **[PLATFORM] Support access is for active businesses only.** A grant works only while the business is
     active, so a suspended business cannot be looked into even with a grant that has not expired. If staff need
     to help a suspended business, resume it first. The automated review of the closing code asked for this.

110. **[PLATFORM] Restoring one business never restores access or in-flight work.**
     `python -m govbid.ops.backup restore-tenant` (run as the table owner; it takes the business's tables briefly and
     sets the history guards aside for one transaction) puts a business's data back from a backup. It refuses if the
     business still has any data or files, checks the signature and the fingerprint first, copies and checks the
     files before it touches the database, and verifies the result against the backup or changes nothing. A backup is
     a picture of an earlier moment, so (an independent review found that restoring it as it stood would have brought
     back a duplicate real send and a rotated password): **no session or support grant is restored; every user comes
     back deactivated with an unusable password and without the release permission; only the one owner the
     operator names comes back, with a NEW password the operator supplies (`--reactivate-owner`,
     `--owner-password-stdin`); the business comes back with its kill switch ON and dry-run ON, every channel
     disabled, its jobs cancelled and its WhatsApp numbers un-verified; and every bid whose final send was
     approved but is not shown sent in the restored data gets an item for a person** ("it MAY already have been
     delivered: look in the sending mailbox"). Its owner turns the business back on deliberately. The restore is
     written to both audit trails. Backups are made from one database snapshot and signed with `BACKUP_SIGNING_KEY`
     (keep it OFF the backup store); an unsigned backup is refused unless the operator says to trust where it was
     kept, and a changed manifest or a dump re-signed with another key is refused. A business deleted for good cannot
     be restored. *Still true:* nothing can know whether the buyer received a bid sent after the backup; only a
     person looking at the mailbox can.

111. **[PLATFORM] Draft saves check the version being edited.** A person's save of a section names the version
     they were editing (`expected_version`, 0 for a new section) and the server refuses any other with 409; the
     check and the write share a per-section lock (its key names the business as well as the bid and the section, so
     two businesses editing their own drafts of one shared tender never wait on each other), and a bid cannot hold
     two sections with one number (a unique index, created unless old data already breaks it). An agent run takes
     the same lock and refuses to overwrite a section that someone else changed after the run began (it compares the
     section's `updated_at` with the run's start on the application's clock, so a database on another host with a
     clock seconds away could allow or refuse wrongly at the edges; keep the hosts' clocks in step). *Not covered:*
     two runs of the SAME agent overwriting each other (the job queue allows one active job per bid, so they do not
     run at once). *Phase 11 wrote this up in plain language: see 120.*

112. **[PLATFORM] Backups outlive deletion.** Deleting a business removes it from the live database and the live
     store. A backup taken before that still contains it until the backup is rotated out. *Owner and lawyer:* make
     backup retention no longer than the promise you make about deletion, and say in the contract that backups
     are cleared on that schedule. Nothing in the code can enforce this; PLATFORM_OPERATOR_CHECKLIST.md lists it.

113. **[PLATFORM] The browser policy keeps `style-src 'unsafe-inline'`.** Scripts run only with the request's
     one-time nonce (no `unsafe-inline`, no `unsafe-eval` in production; a script or event handler injected into the
     page's HTML is blocked, proved in a real browser). React writes inline style attributes and the component
     library injects style elements, and a style cannot run code, so styles are not nonced. `'strict-dynamic'` is on,
     as Next's own guidance recommends: a script that the app's own trusted code creates is allowed.

114. **[PLATFORM] Metrics are for the platform, per route, not per business.** `/api/metrics` is served only to a
     holder of `METRICS_TOKEN` and not at all when it is unset. It counts requests by route template (never a raw
     path), jobs, escalations, model tokens and cost, the platform's switches, feed freshness and audit-chain
     health; the number of distinct series is capped. There is no per-business metric (a noisy neighbour shows up in
     the usage report, not live). Alert rules are in `ops/alerts.yml`; a test checks that each names a metric that
     exists. Nothing receives them until someone points a Prometheus and an alert manager at it.

115. **[PLATFORM] Usage is recorded, not billed.** `GET /api/platform/metering` and a business's own
     `GET /api/tenant/usage` give, for a half-open UTC period, model calls, tokens, cost, and what the business did.
     A call with no configured price is counted as unpriced and the report says `complete: false`: it is never
     free. Cost uses the per-token prices in settings (`LLM_*_USD_PER_MTOK`), so a billing run before those are set
     has no cost to bill. Each report carries a checksum. Billing, invoices and taxes are out of scope.

116. **[PLATFORM] The delivery pipeline is in the repository; its enforcement is in GitHub.** CI runs everything
     (including a separate cross-tenant job) and the **CI gate** job passes only if every job did; deploys need CI,
     go to staging from `main`, and to production only by hand. Tests read these files and fail if a net is
     removed. But *requiring* the gate before merge, creating the staging and production environments, giving each
     its secrets and requiring a reviewer for production are settings in GitHub that no file can make. The
     Railway service names (`govbid-api`, `govbid-api-staging`) are assumed. CI has never run (nothing has been
     pushed), and the Docker images have never been built here (no Docker daemon).

117. **[PLATFORM] Second factor (TOTP) with recovery codes, required of every platform staff member, every business
     owner and everyone who holds the release permission.** Built in Phase 11 (`govbid/auth/totp.py`, `mfa.py`,
     migration 021). *How it works:* the password alone never makes a session for such a person; it makes a sealed
     five-minute challenge, and the session exists only after a code from an authenticator app (or a recovery code)
     is shown. A person who must have one and has none sets one up first (a setup key, then a code, then ten
     recovery codes shown once). A code works once (the step is recorded atomically), is accepted one step either
     side of the server's clock (a phone more than about half a minute off the server will not work), and a wrong one
     counts toward the same lock-out as a wrong password. **Replacing the authenticator or asking for new recovery codes
     needs a code from the current authenticator now** (a session that showed one at sign-in is not enough: a stolen
     session could otherwise swap in its own device), and a wrong code there counts toward the lock-out too: at the
     limit the account is locked and every session of the person ends. The secret is
     sealed with `CREDENTIAL_ENCRYPTION_KEY` together with whose it is (a sealed secret copied into another person's
     row is refused); recovery codes are stored only as salted hashes. *Who must:* computed from who the person is,
     not stored, and checked on **every request**, so a person who is made an owner or given the release permission
     while signed in loses that session at their next request and must set one up to get back in. *Losing it:* three
     ways back and none is "support": a recovery code; another owner of the same business resets it (audited, the
     person is signed out everywhere); the operator at the deployment's command line
     (`python -m govbid.auth reset-mfa`, which needs the service's own credentials, a name, a reason and how the
     identity was confirmed, and is written to both audit trails). **A support grant is read-only, is consulted by
     none of them, and could perform none of them; platform staff cannot reset a business user's factor or one
     another's** (a test tries every route staff have, with a live grant). A restore from backup does not bring any
     factor or recovery code back (a code spent since the backup would be good again): everyone sets up a fresh one.
     `MFA_ALLOW_UNENROLLED` (development and tests only, refused in production) waives the requirement for someone who
     has not set one up; someone who has is always asked. *Known limits:* the first setup is protected only by the
     password (nothing earlier exists to ask for); there is no QR code (the key is shown to type, or a link for a
     phone); no SMS and no passkeys; a viewer cannot set one up (a viewer can change nothing); a person alone as
     their business's only owner who loses the phone AND the codes needs the operator; there is no waiting period or
     notice to the business before an owner's reset. *Owner:* decide whether to (a) require it of every approver, (b)
     add passkeys, (c) require a second operator, or a delay and an email to the business, for the operator's reset.

118. **[PLATFORM] The images are built from unpinned dependencies.** `requirements.txt` lists minimum versions only,
     so each build installs whatever is newest (the first image built here picked up FastAPI 0.165, openai 3 and
     anthropic 2, newer than the development environment's). CI and the image therefore agree with each other, but a
     build tomorrow can differ from the one tested today, and a new release of a library can break a deploy that
     passed. *Fix when you decide:* a lock file (`pip-compile --generate-hashes`) used by CI and the Dockerfile, and a
     scheduled job that proposes upgrades. Not done: it changes how every dependency is updated.

119. **[PLATFORM] What the deploy workflow does not do, and what its target needs.** Reviewed in Phase 11 against the
     built images (the list the owner must act on is in `PRODUCTION_READINESS.md`, Part 3.2). In short: it migrates and
     deploys **only the API** (`govbid-api`), not the web app or the worker, builds from source on the host rather
     than shipping the image CI tested, and assumes Railway's behaviour for ports, volumes and health checks, which
     has not been run here. The API and the worker keep documents on a local disk that both must see, which one
     Railway volume cannot give two services: run the worker inside the API (`WORKER_ENABLED=true`, the supported
     single-process form) or move documents to object storage (not built).
     *Measured on the images:* the web app's server forwards a client's `X-Forwarded-For` **untouched** and adds nothing of
     its own, so `TRUSTED_PROXY_HOPS` must count only edge proxies in front of it that append the connecting address (one
     edge proxy: 1; none: 0); set too high, a client chooses its own rate-limit address. The compose stack uses 0.

120. **[PLATFORM] Q111 in plain language.** *The defect:* when a drafting run saves a section it refuses if somebody else
     changed that section after the run began, except that it deliberately ignores changes made by the *same* agent.
     So if two runs of the same writing agent ever work on one bid at once, the second to finish silently replaces
     the first's text. *What could go wrong:* a machine draft replaces an earlier machine draft the second never saw;
     nothing a person wrote is lost (a person's edit is always refused against), and nothing approved changes without
     being asked about again (an approval is bound to the exact version). The only time two such runs can overlap is
     when a worker is slow enough to lose its lease and another picks the job up while the first is still going; the
     check also reads the application's clock against the database's, so a server whose clock is seconds off can
     refuse or allow wrongly at the edges. *What fixing it takes:* have each run remember the version of every section
     it read, and save only if the version is unchanged (the same compare-and-set a person's save already uses): a
     few hours to a day, changes the read and save tools, adds tests with two simultaneous runs, and removes the clock
     dependency. The cost of not fixing it is low; the cost of fixing it is a change to how every drafting run saves.

## Environment notes (not decisions)

* The Docker daemon was not running here, so tests use an embedded PostgreSQL 16.2 + pgvector
  0.6.2 (`pgserver`); CI uses a `pgvector/pgvector:pg16` service container through
  `GOVBID_TEST_DATABASE_URL`. Same fixtures, same schema.
* Local interpreters are Python 3.11 and 3.14; CI pins 3.12 and has not run.
