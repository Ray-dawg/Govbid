# TENANT ONBOARDING CHECKLIST

What each **business** (a tenant) must supply, verify and decide before it bids. It replaces the per-business half of
`DEFERRED_TO_DEPLOYMENT.md`; the platform half is `PLATFORM_OPERATOR_CHECKLIST.md`. The same list appears inside the
product as the **onboarding checklist** on the settings screen (legal name, facts, rate card, mailbox, budgets, owner;
then alerts and going live, which are optional).

Numbers like (Q46) point to `OPEN_QUESTIONS.md`. Items marked TENANT there are the ones below.

Nothing here lets a business do more than the platform allows: the platform's kill switch, suspension and budget
ceiling override anything a business sets. A business's data, settings and files are visible to that business only.

**A new business starts with dry-run ON, budgets 0, no channels, an empty knowledge base and autodrive off.** Until
each item below is done, the default shown is what happens, and it always means the system does less: nothing
spends, nothing sends, nothing is asserted, a person decides.

Who does what: the **owner** can do everything, including **releasing a bid** (the final approval to send). An
**approver** can decide the earlier approval gates, reject any gate, and enter or edit facts, rates and drafts, but
cannot verify them, change settings, channels, controls or users, **or release a bid unless the owner has ticked "may
release" for them** (Settings, Team). A **viewer** can only read.

---

## Part 1. The business itself (required)

| # | What | Why | Default until done |
|---|---|---|---|
| 1.1 | **Acknowledge where your data goes (Q8, Q40).** Tender and company text is sent to the platform's language-model and embedding providers; documents are stored by the platform. Read what the platform operator tells you about regions before you enter facts | You decide whether that is acceptable for your business | Nothing is sent anywhere until a model is configured by the platform and you set a budget |
| 1.2 | **Legal name (Q1, Q65).** Enter and verify a `corporate` fact with key `legal_name` and the exact registered name; add the business number | A bid cannot be packaged without it, and the name on the package must match the legal name the sending mailbox is registered to (a mismatch is a hard failure) | No bid can be packaged |
| 1.3 | **Owner account.** **Your first sign-in sets up a second factor:** after your password you are asked to add an authenticator app (1Password, Google Authenticator, Authy...) with a setup key, type the code it shows, and **save the ten recovery codes somewhere other than your phone** (a password manager, or on paper). From then on every sign-in needs a code. Then change the temporary password you were given; add the other people and give each a role (owner / approver / viewer). **Decide who may release a bid**: it is the owner, plus any approver you name by ticking "may release" in Settings, Team; nobody has it by default (Q108), and **anyone you give it to must also set up a second factor** (their old session stops working and they set one up at their next sign-in; Q117). One email address belongs to one business (Q99) | Everyone signs in to this business only | Owner only |
| 1.3a | **A colleague lost their phone.** They sign in with a recovery code. If they have none, **an owner resets their second factor** (Settings, Team, "Reset second factor"; it asks for a reason and is written to your audit log) and they set up a new one at their next sign-in. If you are the **only** owner and you lose both the phone and the codes, only the platform operator can help, after confirming it is you some other way | A second factor is only worth having if it cannot be talked away: **platform support cannot reset it, even with a support grant** (Q117) | Whoever lost it cannot sign in |
| 1.4 | Decide who will **verify** facts (an owner does; entering can be an approver) and whether you want a second person to do it (Q59) | The person who enters a fact can be a different person from the one who verifies it | An owner can verify what they entered |

## Part 2. Company facts only you can supply (and verify, with a source)

The knowledge base is **empty on purpose** (Q53). Drafts may assert only **verified, sourced, unexpired** facts; a
missing fact becomes a blocking "NEEDS INPUT". Enter each fact, then have an owner verify it with its source.

* [ ] Every certification and registration the business really holds, each with its source and expiry; then a `certifications_complete` status record when the list is complete, so "not held" can count (Q46, Q53).
* [ ] Whether the business is an Indigenous business under PSIB: status record `indigenous_business` (Q46, Q53).
* [ ] Key personnel and past projects you can evidence (Q53).
* [ ] Insurance and any supply arrangements or standing offers you hold (Q27).
* [ ] **Every rate you will price from (the rate card)**, each verified with a source. No rate card means no price and a person's queue item; the system never invents a price (Q56).
* [ ] Set a reminder for expiry dates: a fact or rate that expires stops being usable and blocks drafts, but **nothing warns you in advance yet** (Q60).

## Part 3. Scope and policy you can set for yourself

Each is implemented with the default shown; change it in settings if you want something else.

| # | Item | Setting | Default |
|---|---|---|---|
| 3.1 | Which shared tenders become your bids: departments, procurement categories, keywords (Q4, Q27, Q38) | `interest` | Empty: every tender in scope. **Set one**, or the queue is hundreds of items |
| 3.2 | Closing-time hard stop: a tender closing sooner is not bid on (Q45) | `min_hours_to_close` | The platform's 72 hours; you may raise it, never lower it |
| 3.3 | Decide scope yourself where the feed does not (construction mixed with other categories, no category) (Q49) | per bid | Left to a person |
| 3.4 | Hide RFIs and ACANs; bid unattended on standing offers (Q27, Q37) | not built | Shown; never eligible for the autonomous path |
| 3.5 | Language: English-only drafts are acceptable for bilingual tenders (Q57) | not built | Assumed yes; French-only goes to a person |
| 3.6 | Which certifications beyond ISO and Controlled Goods count; security-requirement tenders (Q45) | not built (a platform rule) | Security-gated tenders excluded |
| 3.7 | Rejection mapping, retry limits, autodrive (Q14, Q22–Q24) | per bid `autodrive` | Off; opt a bid in yourself. A rejection at qualification switches it off |
| 3.8 | Time zone for alerts (Q76) | not built | UTC |

## Part 4. Controls (owner only)

| # | Control | Default | Notes |
|---|---|---|---|
| 4.1 | **Token budgets** per bid and per day; spend budgets in USD if the platform has set model prices (Q11) | 0 (nothing may spend) | The platform also has a ceiling over all businesses, so a budget alone may not be enough |
| 4.2 | **Dry-run** | **On** | Nothing leaves while it is on; the message that WOULD have gone is kept as evidence |
| 4.3 | **Kill switch** | Off | Yours; the platform's switch and suspension also stop you |
| 4.4 | Unattended value cap and autonomous channels (Q3, Q67). **Today these do nothing: the platform has switched unattended release off for everyone (Q95), so every bid is released by a person** | Cap 0, no channels | Leave off until a real send to your own mailbox has been seen working. Even then a bid also needs a Government of Canada address, opt-in, nothing open in the queue, and **no other business bidding on the same tender** (the platform holds those for a person, Q95) |

## Part 5. Channels (none is configured; none can send)

| # | Channel | You provide | Default |
|---|---|---|---|
| 5.1 | **Bid mailbox** (Q61–Q71) | In settings: SMTP host, port, security, username, **password** (encrypted and never shown again), `from_address`, `sending_domain` (must be the domain of the From address, with SPF and DKIM set up by you), optional `copy_to`, and the **legal name** this mailbox belongs to | With no mailbox, live mode refuses to ask for approval; manual hand-off still works. **A bid is sent only from the mailbox of the business whose legal name is on the package** |
| 5.2 | **Alert email** (Q72) | The `notify` channel: recipient address and From address; optionally `notify_min_severity` (never below the platform's floor) and `notify_max_per_day` | Alerts stay in the in-app inbox |
| 5.3 | **WhatsApp.** **Not available: the platform has WhatsApp switched off for every business (Q98).** Alerts reach you by email and in the Inbox. Skip this item | Off |
| 5.4 | **Buyer replies** (Q78) | Optionally a dedicated mailbox | Not read; you record acknowledgements yourself |
| 5.5 | **Support access** (Q106) | Grant platform staff time-limited, read-only access to your bid content only if you want help; revoke it any time | None. Staff cannot see your bid content without an active grant, and every use is audited in your log |

## Part 6. Things to check yourself with the real systems (`[U]`)

* [ ] **A real alert**: send a test alert to your own address with dry-run off (Q82).
* [ ] **A real send** to **your own mailbox**, dry-run off, one bid, watched, before any real tender (Q71). Check what arrived and record the acknowledgement.
* [ ] Read the audit log after your first drafts to see what the writer did and what the prose check blocked (Q54, Q58).
* [ ] Download your **export** and confirm it contains your data and nothing else. **Take a fresh one before you ever leave:** when the platform closes a business nobody there can sign in, and its data is deleted for good after the retention period (30 days unless your contract says otherwise).
* [ ] **Support access.** If you ever ask the platform's staff for help, you give them read-only access from Settings, for up to 72 hours, and you can see in your audit log exactly what they looked at and take it back at any time. They have no access otherwise.
* [ ] Sign in as a viewer and an approver to confirm each sees only what you intend.

## Part 7. Your first supervised run: the order I recommend

1. Sign in, change the password, add the people, set the **legal name** and verify it.
2. Enter and verify your facts and rate card (Part 2). Set an `interest` filter (3.1).
3. Set small token budgets. Leave **dry-run on**. Pick one tender you are prepared to lose and take it through draft and review in dry-run; read the audit log.
4. Configure the **bid mailbox** to your own mailbox. Send a test alert to yourself.
5. Take one bid through the final gate with dry-run **off** and the mailbox pointing at yourself; check what arrived.
6. Only then point the mailbox at your real bid address. Consider unattended release (4.4) last, with a low cap and a tender you are prepared to lose.

## What the platform decides for you (not yours to set)

Closing-time floor, the retention and deletion policy, the same-tender overlap rule, how a suspension works, which
channels exist, the model and its region, and the ingestion and classification of tenders are the platform's. They are
listed in `PLATFORM_OPERATOR_CHECKLIST.md` and marked PLATFORM in `OPEN_QUESTIONS.md`. Ask the operator for the current
answers before you rely on them: **deletion and retention in particular are not decided yet** (Q97), so nothing of yours is deleted.
