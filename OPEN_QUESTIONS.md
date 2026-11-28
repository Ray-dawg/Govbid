# OPEN QUESTIONS

Decisions that were not covered by the owner record and where a wrong guess would be costly. For
each: what I did (the most conservative option) and what the owner should confirm. Newest first
within a phase.

## Phase 0

1. **Bidding entity details.** The owner record gives the legal name only ("Ray's G-contracting
   Service Corp"); the business number was blank.
   *Done:* the `company_profile` row carries only that name, `verified=false`, every other field NULL.
   No registration, certification, clearance or personnel is asserted anywhere.
   *Owner:* supply the business number and any registrations *with evidence* when the Phase 6
   knowledge base exists. Until then drafts cannot assert any company fact.

2. **LLM model id.** Blank in the owner record.
   *Done:* `LLM_MODEL` is configuration with no default; agents raise `ConfigError` and the API
   returns 503/409 rather than guessing. Nothing in the code names a model (a test enforces it).
   *Owner:* choose the model and set `LLM_MODEL` + `ANTHROPIC_API_KEY` before any agent can run.

3. **Bid value cap for unattended actions** is blank, so the default **0** applies: nothing may act
   unattended. (Phase 1 stores it in `system_controls.unattended_value_cap`, default 0, with the enforcement function `unattended_allowed()` ready for the Phase 7 adapters.)

4. **Tender scope identifiers.** The owner record says goods, services, and goods related to
   services, but gives no UNSPSC/GSIN list and no value ceiling.
   *Plan:* in Phases 4-5 the scope hard stop will **fail closed**: a tender whose category cannot
   be matched to an explicit allow-list goes to the human queue. The allow-list and value ceiling
   will be a settings table the owner edits.
   *Owner:* provide the UNSPSC/GSIN families and a ceiling, or approve starting with "everything
   goes to the human queue".

5. **Forward-only migrations.** There is no `down`. The previous runner's rollback only deleted the
   tracking row and never reverted schema, so it was not a real rollback either.
   *Done:* applied migrations are checksummed; editing one is refused. Recovery path = restore a
   backup + ship a new forward migration.
   *Owner:* confirm this is acceptable, and confirm backups exist for whichever database you use.

6. **Was any database ever provisioned from the original repo?** I assumed no (single commit, no
   deployment evidence). Migrations 005 and 009 were edited (005 idempotent, 009 had invalid SQL).
   If an old database exists, do **not** point the new runner at it: it has no record of 000-010 and
   would try to apply them on top of the old schema. Tell me and I will write an adoption
   migration instead.

7. **WhatsApp channel.** The owner record says single operator with the web UI as the product
   surface; the original code also exposes a WhatsApp webhook that is currently exempt from auth
   and unsigned (open item #4, Phase 1).
   *Done in Phase 1:* the webhook now requires Meta's HMAC signature and a sender allow-list and
   refuses everything when the app secret is not configured (see question 13).
   *Owner:* do you want the channel at all? Removing it shrinks the attack surface.

8. **Data residency for tender text and company data.** The embedding provider (OpenAI/Voyage) and
   the LLM provider receive tender and company text outside Canada unless arranged otherwise, and
   the PRD claimed Canadian residency.
   *Done:* nothing sends data anywhere in this phase (all external calls are faked in tests).
   *Owner:* decide before any live run; choose the Postgres host region accordingly.

9. **"Myra AI Inc." sample content.** The original seed data described a different company with
   specific people, clearances and results. It is no longer seeded; it is kept under
   `govbid/tests/fixtures/unverified_dev_seeds/` as unverified sample test material only.
   *Owner:* if that was a prior/alternate entity of yours, say so; otherwise it can be deleted.

10. **Interim pricing.** `COST_MULTIPLIER` (a made-up 35% margin) and benchmark-percentile pricing
    still exist and still price at $0 when no benchmark exists. They violate the "rate card only"
    rule and are scheduled for removal in Phase 6; until then no price they produce may be used.

## Phase 1

11. **Budgets default to 0, so nothing can spend until you set them.** The owner record gave no
    token or spend limits. The conservative reading of "budgets per bid and per day" is that a
    missing budget means no budget to spend.
    *Done:* `daily_token_budget` and `per_bid_token_budget` default to 0 and are always enforced;
    every agent run and every copilot/WhatsApp reply is refused (before any model call) until you
    set them. Spend budgets (USD) are optional (0 = not enforced) but, once set, require
    `LLM_INPUT_USD_PER_MTOK` / `LLM_OUTPUT_USD_PER_MTOK`, otherwise they refuse rather than guess.
    *Owner:* choose the numbers (suggest starting low and raising after you see real usage) via
    `PUT /api/controls`. I did not invent defaults.

12. **Dry-run is ON by default.** Nothing outbound (WhatsApp replies now, email in Phase 7) leaves
    the system while it is on; the intended message is written to the audit log as `would_send`.
    *Owner:* turn it off in `/api/controls` only when you want real messages, and only after the
    WhatsApp credentials are real. Unattended value cap (default 0) and autonomous channels
    (default none) are in the same table and enforce the owner decisions "cap blank = 0" and
    "autonomous channels: none".

13. **WhatsApp channel needs three settings or it stays off:** `WHATSAPP_APP_SECRET`,
    `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_ALLOWED_SENDERS`. Question 7 still stands (do you want the
    channel at all?); Phase 1 only made it safe to leave on. The sender's phone number is no
    longer sent to the model provider.

14. **Where a rejection sends the bid ("return the bid to the prior stage").** My reading, per
    gate: `qualification` rejected -> stays at `discovered` (there is nothing earlier) with the
    feedback attached; `compliance` rejected -> back to `decomposition` (drafting is re-run);
    `review` rejected -> back to `drafting`; `submission` (Phase 7) -> back to `review`. Feedback
    is stored in `bid_feedback` and handed to the agents that re-run.
    *Owner:* confirm or correct the mapping (it lives in one table, `orchestrator/gates.py`).

15. **Account lockout can be used against you.** 5 wrong passwords lock the account for 15
    minutes (`LOGIN_MAX_FAILURES`, `LOGIN_LOCKOUT_MINUTES`); the login endpoint is also limited to
    5/min per address. Anyone who knows the operator's email could lock you out repeatedly. I kept
    lockout because the alternative (unlimited guessing per account) is worse for a single
    high-privilege account. *Owner:* if you would rather rely on the rate limit alone, set
    `LOGIN_MAX_FAILURES` very high.

16. **Rate limits are per process and per client address.** Behind a reverse proxy you must set
    `TRUSTED_PROXY_HOPS` to the number of proxies, otherwise every user shares the proxy's
    address; with several worker processes each enforces its own window. A shared store is a
    Phase 10 item.

17. **One role.** `users.role` only allows `admin` (owner decision: single operator). Adding a
    read-only or second role later needs a migration and a decision about what each may approve.

18. **Session transport.** Sessions are bearer tokens (12h, no refresh). The frontend (Phase 9)
    must decide between keeping the token in memory (lost on reload) or an HttpOnly cookie
    (needs CSRF protection and a CORS-with-credentials change). Not decided now.

19. **The audit log is tamper-evident, not tamper-proof.** The database refuses edits and
    deletes and the hash chain exposes any change made by someone with table-owner rights, but an
    owner could still disable the triggers. For production use a non-owner application role and
    copy the log off the database host (Phase 10). *Owner:* decide where the off-box copy goes and
    how long records must be retained.

20. **Behaviour changes you may notice.** A tool failure (database down, unreadable document,
    provider error) now ends the agent's run with an error instead of being reported to the model
    to "work around". The pricing agent has no tool that writes a price (so no $0 line items; real
    pricing is Phase 6). `IngestionAgent` is no longer started by any path (uploads and WhatsApp
    PDFs create bids deterministically); its replacement is Phase 4.

21. **Everything LLM-facing is untested against a real model.** See PROGRESS.md "Deferred".
    Before trusting any agent output, run a supervised pass with a real `LLM_MODEL` on a
    non-sensitive tender and read the audit log (`GET /api/audit`) to see exactly what it did.

## Phase 2 (orchestrator)

22. **Unattended driving is opt-in per bid, default off.** Nothing is driven until you call
    `PUT /api/bids/{id}/autodrive {"enabled": true}`. The alternative (drive every ingested bid)
    spends money on bids nobody chose, and classification (Phase 4) does not exist yet to decide
    which bids are eligible. *Conservative choice made.* *Owner:* once Phase 4 exists, say whether
    DIRECT bids should be opted in automatically.

23. **What a rejection does.** A rejection that sends the bid to an earlier stage (compliance ->
    decomposition, review -> drafting) re-runs those agents by itself, with your feedback, if the
    bid is opted in. A rejection that leaves the bid where it is (qualification) switches
    unattended driving **off** and waits for you, because re-running the same agent on the same
    tender with "out of scope" would usually give the same answer and cost money. You can ask for
    another pass with `POST /api/bids/{id}/advance`. *Owner:* confirm, or say which gates should
    loop automatically.

24. **Retry limits.** A failing step is tried `JOB_MAX_ATTEMPTS` (3) times with backoff 30 s, 60 s,
    ... capped at 15 min, then the bid is escalated and not touched again until a human resolves
    it. A killed worker counts as an attempt. The kill switch and spent budgets do not count: they
    pause the work, re-checked every `JOB_HALT_RECHECK_SECONDS` (60). There is no cap on
    reject-and-re-run loops by a human (each needs you; the per-bid token budget bounds the
    cost). *Owner:* adjust the numbers or ask for a cap.

25. **Where the worker runs.** Recommended for production: a separate worker process
    (`python -m govbid.orchestrator.worker`; `docker compose` has a `worker` service); several
    are safe. `WORKER_ENABLED=true` runs one inside the API process, fine for a single operator,
    but an API restart then interrupts a running stage (it is recovered, not lost). *Owner:*
    decide, and say whether the budgets you set should cover unattended runs.

26. **`/advance` changed meaning.** It used to run the LLM inside the HTTP request; it now queues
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

27. **Which notices become bids.** Every notice in the open-tender feed is stored (so amendments and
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

28. **Closing times.** The feed publishes closing times in a fixed UTC-05:00 offset all year (its data
    dictionary says so explicitly: a "13:00" value in summer is 2 pm in Ottawa). That is how they are
    stored. A tender that has no closing time is refused. The deadline rules that use these times
    (Phases 5 and 8) should keep a safety margin; they are not built yet.

29. **Polite access to public data.** Only the official files at `canadabuys.canada.ca/opendata/pub/`
    are read (Open Government Licence - Canada): the host is fixed in code and cannot be changed by
    configuration. One request per `INGEST_MIN_REQUEST_INTERVAL_SECONDS` (5), conditional requests so
    an unchanged file costs a header, the open file about hourly at most (the feed itself refreshes
    about hourly). Scheduled ingestion is **off** (`INGEST_ENABLED=false`) until you turn it on.
    *Owner:* put a contact address or URL in `INGEST_USER_AGENT`, and tell me if you want a different
    interval. W25 (legal review of automated access and terms) is still yours.

30. **Kill switch and ingestion.** The scheduled ingestion stops while the kill switch is on, like the
    other jobs that reach outside the system. A manual run (`POST /api/ingestion/runs`, the CLI) still
    works: it is the operator's act, spends nothing, and cancellations matter most while things are
    paused. *Owner:* say if the kill switch should block manual runs too.

31. **What a change does to a bid already under way.** If the tender behind a bid that is past
    `discovered`, opted in for driving, or waiting on an approval or a job is **amended** (anything
    material: description, documents, closing time, category, notice type, status), **cancelled**,
    **closed**, **reopened** or **disappears** without explanation, unattended driving is switched
    **off** and an escalation (`tender_amended`, `tender_cancelled`, `tender_closed`,
    `tender_missing`) is opened for a human. Nothing is restarted automatically after you resolve it.
    A cancelled or closed tender (or one past its closing time) is also never driven, whatever else
    is true. Not done yet: an amendment does not by itself invalidate approvals already given on
    earlier drafts; re-running requirements and drafts against the amended documents belongs to
    Phases 5-6.

32. **Duplicates across sources.** One row per CanadaBuys reference number. The same solicitation
    published under different reference numbers (a MERX copy, a "Step 1 / Step 2" pair) is **not**
    merged, and a tender you upload by hand or through WhatsApp is **not** matched to its feed notice.
    Merging is guesswork that could hide a tender; I left it. *Owner:* say if you want matching by
    solicitation number.

33. **Tenders start being tracked when first seen open.** There is no backfill of tenders that opened
    and closed before the first run, and expired/cancelled notices for tenders never seen open are
    ignored. The per-fiscal-year status files are only read for tenders that disappeared from the
    open snapshot (at most every 6 hours), the current and the previous fiscal year.

34. **Language.** The feed has no reliable language field (a notice with an empty English description
    is not necessarily French-only). French-only detection, and sending those to the human queue,
    needs the documents and is done in Phase 4. Until then `description` is the English text, or the
    French text when there is no English.

35. **Legacy awards scrapers are off by default** (`AWARDS_SCRAPE_ENABLED=false`). They read CanadaBuys
    web pages with guessed selectors for price benchmarks the bidding flow no longer uses (pricing
    comes from your rate card, Phase 6). Previously they started with the scheduler. *Owner:* say if
    you want them removed altogether.

## Environment notes (not decisions)

* The Docker daemon was not running here, so tests use an embedded PostgreSQL 16.2 + pgvector
  0.6.2 (`pgserver`); CI uses a `pgvector/pgvector:pg16` service container through
  `GOVBID_TEST_DATABASE_URL`. Same fixtures, same schema.
* Local interpreters are Python 3.11 and 3.14; CI pins 3.12 and has not run.
