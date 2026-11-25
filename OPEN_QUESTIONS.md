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
   unattended. (Enforcement arrives in Phase 1/7; recorded here so the default is not lost.)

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
   *Plan:* Phase 1 will require Meta's HMAC signature and a sender allow-list and will refuse to
   process anything when the app secret is not configured.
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

## Environment notes (not decisions)

* The Docker daemon was not running here, so tests use an embedded PostgreSQL 16.2 + pgvector
  0.6.2 (`pgserver`); CI uses a `pgvector/pgvector:pg16` service container through
  `GOVBID_TEST_DATABASE_URL`. Same fixtures, same schema.
* Local interpreters are Python 3.11 and 3.14; CI pins 3.12 and has not run.
