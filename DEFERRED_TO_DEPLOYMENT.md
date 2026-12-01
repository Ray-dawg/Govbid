# DEFERRED TO DEPLOYMENT

Everything the owner has to decide, supply or confirm, filed in one place to be dealt with **at deployment /
"full testing"**, as the owner instructed. Nothing here blocks development: until each item is settled, the
**conservative default listed in the right-hand column is what the system does**, and that default always means
*it does less* (nothing spends, nothing sends, nothing is asserted, a person decides).

Numbers like (Q36) refer to `OPEN_QUESTIONS.md`, which has the full reasoning. Evidence tags and phase detail are
in `PROGRESS.md`. This file is the checklist; the other two are the reference.

How to use it: work top to bottom. Part 1 must be done before the system can do anything real. Part 7 is the order
for the first supervised live run.

---

## Part 1. Needed before the system can do anything real

| # | What | Why it is blocked | Default until done |
|---|---|---|---|
| 1.1 | Create the admin account (single operator, one role) (Q17) | No login exists until you make it | API refuses everything without a session |
| 1.2 | Choose `LLM_MODEL` and set `ANTHROPIC_API_KEY` (Q2) | No model id is hard-coded, by rule | Every agent refuses to run |
| 1.3 | Set token budgets per bid and per day (`PUT /api/controls`); if you set a spend budget also set `LLM_INPUT_USD_PER_MTOK` / `LLM_OUTPUT_USD_PER_MTOK` (Q11) | I will not invent a budget | Budgets are 0: nothing may spend |
| 1.4 | Pick the database host and region; confirm backups exist; confirm forward-only migrations are acceptable (Q5, Q6, Q8) | Recovery path is "restore a backup, ship a new migration" | Local embedded Postgres only |
| 1.5 | Decide data residency: tender and company text goes to the LLM and embedding providers (Q8, Q40) | The PRD claimed Canadian residency; the providers may not honour it | Nothing is sent anywhere |
| 1.6 | Put a real contact in `INGEST_USER_AGENT` (Q29) | Polite-access rule | Ingestion is off (`INGEST_ENABLED=false`) |

## Part 2. Legal and policy decisions (yours; I cannot make these)

| # | Decision | Default until decided |
|---|---|---|
| 2.1 | **robots.txt (Q36). Read this one.** Both tender-document hosts tell generic clients `Disallow: /`. Is automatic fetching of (a) the open-data feed files and (b) tender documents acceptable? Do you want to ask CanadaBuys for a sanctioned route? Legal review of automated access and terms (W25) | Feed ingestion is allowed once switched on; **document downloads are blocked** and every tender goes to the human queue until you upload documents yourself or set `DOCUMENT_FETCH_IGNORE_ROBOTS` |
| 2.2 | Should the WhatsApp channel exist at all (Q7, Q13)? Removing it shrinks the attack surface | The webhook refuses everything until three secrets are set |
| 2.3 | Where may tender documents be stored, and may they leave Canada (Q40)? Which object-storage provider | Local disk, content-addressed |
| 2.4 | Retention period and an off-box copy of the audit log (Q19) | Log is tamper-evident, not tamper-proof, and lives only in the database |
| 2.5 | Malware scanning of uploaded forms (Q70) | Type/size/macro checks only, no scan |
| 2.6 | A second person to verify certifications or high-value facts (Q59) | One admin can verify what they entered |

## Part 3. Company facts only you can supply (and verify, with a source)

The knowledge base is **empty on purpose** (Q53). Drafts may assert only verified, sourced, unexpired facts; a
missing fact becomes a blocking "NEEDS INPUT". Through `/api/kb/facts` and `/api/kb/rates` (the screen arrives in
Phase 9) enter **and verify**:

* [ ] Legal name: key `legal_name`, value *Ray's G-contracting Service Corp.* (or the exact registered name). Without it **no bid can be packaged** (Q65). Also the business number (Q1).
* [ ] Every certification and registration the company really holds, each with its source and expiry; then a `certifications_complete` status record (Q46, Q53).
* [ ] Whether the company is an Indigenous business under PSIB: status record `indigenous_business` (Q46, Q53).
* [ ] Key personnel and past projects you can evidence (Q53).
* [ ] **Every rate you will price from** (the rate card). No rate card means no price and a human-queue item (Q56).
* [ ] Supply arrangements / standing offers the company holds (Q27).
* [ ] Whether "Myra AI Inc." sample content was ever yours; otherwise delete the fixtures (Q9).

## Part 4. Scope and policy numbers to confirm or change

Each is implemented with the value shown; confirm or correct. Most live in one place (a setting or one table).

| # | Item | Current value / behaviour |
|---|---|---|
| 4.1 | Scope allow-list: UNSPSC/GSIN families and a value ceiling (Q4) | Only construction-only is excluded automatically; anything unmatched goes to a person |
| 4.2 | Hide RFIs and ACANs outright? Bid on standing offers / supply arrangements unattended? (Q27, Q37) | Shown; never eligible for the autonomous path |
| 4.3 | Merge duplicates by solicitation number? (Q32) | Not merged |
| 4.4 | Delete the legacy awards scrapers? (Q35) | Off (`AWARDS_SCRAPE_ENABLED=false`) |
| 4.5 | DIRECT definition: "one stated email address" (Q37); is "email A and B" correctly sent to a person? | As written |
| 4.6 | **Spot-check about a dozen of my 85 hand-labelled tenders** and send any whose true submission method you know (Q42) | Labels are one reader's |
| 4.7 | Which departments, categories, keywords you want to see; the queue is hundreds of items otherwise (Q38) | No interest filter |
| 4.8 | Hard stops: 72-hour minimum (`BID_MIN_HOURS_TO_CLOSE`), the exclusion list, which certifications beyond ISO and Controlled Goods count (Q45) | 72 h; security-gated tenders excluded |
| 4.9 | Do you want an override for a hard stop, and for which (Q51)? | None: a stop that can be clicked away is not a stop |
| 4.10 | Delete the old benchmark pricing library and the old Word/Excel `assembly_service` (Q10, Q56, Q64) | Present but unreachable by the pipeline |
| 4.11 | English-only drafts are acceptable for bilingual tenders (Q57) | Assumed yes; French-only goes to a person |
| 4.12 | Rejection mapping per gate; retry limits; whether unattended runs are covered by your budgets; whether DIRECT bids are opted in automatically (Q14, Q22-Q25) | Confirmed in part (Q23-Q25); autodrive is opt-in per bid |
| 4.13 | Lockout after 5 bad passwords can be used against you; rate limits per process (Q15, Q16) | 5 failures / 15 minutes |
| 4.14 | Should the kill switch block manual ingestion runs too (Q30)? | No |

## Part 5. Channels to configure (none is configured; none can send)

| # | Channel | You provide | Default |
|---|---|---|---|
| 5.1 | **Bid email** (Q61-Q71) | `SMTP_HOST/PORT/USERNAME/PASSWORD/SECURITY`, `SUBMISSION_FROM` (the company's bid mailbox, with SPF/DKIM set up), optional `SUBMISSION_COPY_TO`; confirm email-only automation with manual hand-off for everything else (Q61); confirm how "enabled AND under the cap" is read (Q67) | With no SMTP host, live mode refuses to ask for approval; manual hand-off still works |
| 5.2 | **Unattended release** (Q67) | List `email` in `autonomous_channels` and set `unattended_value_cap` above 0, **only if you want it** | Off: cap 0, no channel. Leave off until a real send to your own mailbox has been seen working |
| 5.3 | **Alert email** (Q72, Q76) | `NOTIFY_EMAIL_TO` (+ `NOTIFY_FROM`); confirm UTC times and the 20-per-day cap | Alerts stay in the in-app inbox |
| 5.4 | **WhatsApp alerts** (Q73) | Register a Meta-approved message template **or** choose email only; the three webhook secrets; `NOTIFY_WHATSAPP_TO` on the allowlist | Off. Free-form text works only inside Meta's 24-hour window |
| 5.5 | **Buyer replies** (Q78) | Optionally a dedicated mailbox so acknowledgements can be *suggested* for you to confirm | Not read; you record them |
| 5.6 | **Award notices** (Q35, Q77) | Turn on `AWARDS_SCRAPE_ENABLED` only after the scraper has been checked against the live site | Off |

## Part 6. Things I could not verify here (`[U]`): do these on the real systems

* [ ] A **supervised real-model pass** on a non-sensitive tender, reading the audit log to see what the model did (Q21, Q43, Q48, Q58, Q79). Nothing LLM-facing has ever run against a real model: classification stage, requirement extraction, qualification, writer, pricing, award intelligence.
* [ ] **A real send** to your own mailbox, dry-run off, one bid, watched (Q71). Real providers differ on authentication, size limits, DKIM and rate limits. Check the 10 MB limit I assumed (Q66).
* [ ] **A real alert**: `POST /api/notifications/test` to your own address with dry-run off (Q82); and a real WhatsApp message if you use it (Q73).
* [ ] **CI has never run** (GitHub Actions, Python 3.12, Docker). All results so far are local on Python 3.11 with an embedded PostgreSQL.
* [ ] OCR and file-type limits on your real documents (Q39, Q41); the 85-tender label set against more tenders (Q42).
* [ ] The CanadaBuys feed shape over time (Q28, Q33): closing times are a fixed UTC-05:00, so near a closing hour in summer a bid may be an hour tighter than it looks (Q68).

## Part 7. Deployment engineering (Phase 10 builds these; you choose the provider)

* Run the worker as its **own process** (`python -m govbid.orchestrator.worker`); with no worker nothing is driven, watched or alerted (Q25, Q81).
* Set `TRUSTED_PROXY_HOPS` to the number of reverse proxies in front of the API; a shared rate-limit store (Q16).
* Use a non-owner database role for the application, and copy the audit log off the host (Q19).
* Object storage in place of local disk for documents (Q40); optionally OCR as a separate service (Q39).
* Explicit CORS origins; HTTPS only; session transport decision (Q18, and Phase 9 notes below).
* Dependency, secret and static analysis in CI; a restore drill for backups (Q5).

## Part 8. First supervised live run: the order I recommend

1. Deploy with **dry-run ON, kill switch available, budgets small**. Create the admin account. Confirm login and that every page shows sensible empty states.
2. Set `LLM_MODEL`, the key and tiny budgets. Run **one** non-sensitive tender through classification and requirements. Read the audit log.
3. Enter and verify the company facts and rates (Part 3). Run one draft; read what the writer did; read what the prose check blocked.
4. Turn on ingestion with a real `INGEST_USER_AGENT`; leave preparation off or upload documents yourself until Part 2.1 is decided.
5. Configure alert email; send a test alert in dry-run, then live to yourself.
6. Configure bid email to **your own mailbox**; take one bid through the final gate with dry-run off; check what arrived; record the acknowledgement.
7. Only then consider unattended release (Part 5.2), starting with a low cap and a tender you are prepared to lose.

---

## Decisions I made during Phase 9 that you may want to revisit

These are added to `OPEN_QUESTIONS.md` as items 85 onward; they are filed here so the deployment review sees them.

| # | Decision | Default |
|---|---|---|
| 9.1 | Session transport: keep the token in `sessionStorage` (now) or move to an HttpOnly cookie with CSRF protection (Q85) | `sessionStorage`, strict CSP, 12 h |
| 9.2 | Anything removed from the prototype you want back: win score, drag between stages, Analytics / Contracts pages, AI-strategy toggles, email digest (Q86) | Removed: nothing behind them |
| 9.3 | Set `API_BASE_URL` for the web app; HTTPS in front of both (Q87) | `http://127.0.0.1:8000` |
| 9.4 | Nonce-based CSP (Q88); screen-reader and cross-browser check; an end-to-end test suite (Q91) | Phase 10 |
| 9.5 | Will you use it on a phone (Q90)? | Desktop layout with a simple menu |

