# Unverified sample content: NOT seeded anywhere

These three files (`company.sql`, `past_performance.sql`, `templates.sql`) are the **original
seed data from the initial commit**. They describe a different company ("Myra AI Inc.") and
contain specific personnel, clearances, certifications, identifiers and quantified past-performance
claims that **nobody has verified**.

They are kept only as sample material for later phases' tests (drafting, knowledge base).
Rules:

* The migration runner never loads them (`govbid/db/seeds/` is the only seed directory).
* They must never be loaded into a database that drafts real bids.
* Anything real must be entered through the knowledge base (Phase 6) as a record with
  `verified`, a source, and an expiry.
* `test_migrations.py::test_no_unverified_fixture_content_is_seeded` fails if any of this
  reaches a migrated database.
