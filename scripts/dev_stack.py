"""A local GovBid stack for developing and checking the web app. Nothing here can reach anything real.

    python scripts/dev_stack.py            # start PostgreSQL (embedded), migrate, seed, serve on :8000
    python scripts/dev_stack.py --reset    # throw the local database away first
    python scripts/dev_stack.py --no-seed  # an empty system (what a fresh deployment looks like)

* The database is an embedded PostgreSQL under ``.devdata/`` (git-ignored). The script REFUSES to run if
  ``DATABASE_URL`` is set: it can never be pointed at a real database.
* The seed is SYNTHETIC. Every tender is titled "[DEMO] ..." with source ``demo``, built through the same
  repositories the product uses so each screen has a real state to show: a tender waiting for a go / no-go,
  one that must go to a person, one stopped by a hard stop, a draft with a gap, a bid waiting for its final
  approval, a bid already submitted. No company fact is verified except the demo ones, which are labelled.
* The shipped safe defaults are left alone: dry-run ON, kill switch available, token budgets 0. So the
  copilot and the agents refuse to run, exactly as they do in a fresh deployment.
* It is multi-tenant like production: the application connects as the unprivileged ``govbid_app`` role (row-level
  security applies to it), migrations run as the database owner, and there are TWO demo businesses so isolation
  can be seen. Sign in with the accounts printed at start-up: ``dev@example.test`` (business owner),
  ``other@example.test`` (the other business) and, at ``/platform``, ``staff@example.test`` (platform staff).
"""

from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / ".devdata"
DEV_EMAIL = "dev@example.test"
DEV_PASSWORD = "dev-only-password-not-a-secret-42"
OTHER_EMAIL = "other@example.test"
STAFF_EMAIL = "staff@example.test"
APP_ROLE_PASSWORD = "dev-app-role-not-a-secret"


_SERVER = None


def start_postgres(reset: bool) -> str:
    import pgserver

    pg_dir = DATA / "pg"
    if reset and DATA.exists():
        shutil.rmtree(DATA, ignore_errors=True)
    pg_dir.mkdir(parents=True, exist_ok=True)
    global _SERVER
    _SERVER = pgserver.get_server(
        str(pg_dir), cleanup_mode="stop"
    )  # keep it: dropping it stops the database
    return _SERVER.get_uri()


async def seed() -> None:
    """Synthetic demo data, through the product's own code."""
    from govbid.db import get_db
    from govbid.kb import pricing
    from govbid.kb import service as kb
    from govbid.models.enums import PipelineStage
    from govbid.orchestrator.hitl import HITLManager
    from govbid.repo import bids as bids_repo
    from govbid.repo import escalations
    from govbid.tests.conftest import force_stage, make_biddable
    from govbid.tests.submission_helpers import classify
    from govbid.tracking import outcomes, sweep

    db = get_db()
    if await db.fetch_val("SELECT count(*) FROM rfps WHERE source = 'demo'"):
        print("demo data already present; not seeding again")
        return
    now = datetime.now(UTC)

    async def tender(
        title: str, dept: str, *, hours: float, value: float, naics: str, sol: str
    ) -> dict:
        bid = await bids_repo.create_bid(
            title=f"[DEMO] {title}",
            solicitation_number=sol,
            department=dept,
            naics_code=naics,
            estimated_value=value,
            closing_date=now + timedelta(hours=hours),
            source="demo",
            description=f"Synthetic demo tender for the local development stack: {title}.",
            db=db,
        )
        await make_biddable(db, bid["id"])
        return bid

    # --- company knowledge base: one verified fact, a few not, one rate -----------------------------
    legal = await kb.create_fact(
        kind="corporate", key="legal_name", title="Legal name",
        statement="DEMO company legal name.", data={"value": "Demo Contracting Corp."},
        created_by="demo-seed", db=db,
    )  # fmt: skip
    await kb.verify("fact", legal["id"], actor="demo-seed", source="DEMO: not a real record", db=db)
    await kb.create_fact(
        kind="certification", key="iso_9001", title="ISO 9001",
        statement="DEMO: holds ISO 9001 (unverified, illustrative).", data={},
        created_by="demo-seed", db=db,
    )  # fmt: skip
    rate = await kb.create_rate(
        role="Demo analyst", unit="day", rate=950, created_by="demo-seed", db=db
    )
    await kb.verify("rate", rate["id"], actor="demo-seed", source="DEMO: not a real rate", db=db)

    # --- 1. a DIRECT tender waiting for the go / no-go decision -----------------------------------
    a = await tender("Managed hosting services", "Shared Services Canada", hours=24 * 20,
                     value=180000, naics="541512", sol="DEMO-001")  # fmt: skip
    await classify(db, a["id"], label="DIRECT")
    await HITLManager(db).request_approval(
        str(a["id"]), "qualification", "QualificationAgent",
        {"QualificationAgent": {"go_decision": True, "score": 74, "rationale": "DEMO: fits the services scope."}},
        stage_from=PipelineStage.DISCOVERED, stage_to=PipelineStage.QUALIFIED,
    )  # fmt: skip

    # --- 2. a portal tender: goes to a person -------------------------------------------------------
    b = await tender("Records digitization", "Library and Archives Canada", hours=24 * 12,
                     value=95000, naics="518210", sol="DEMO-002")  # fmt: skip
    await classify(db, b["id"], label="ARIBA", emails=())
    async with db.transaction() as conn:
        await escalations.raise_escalation(
            conn, rfp_id=b["id"], kind=escalations.THIRD_PARTY_SUBMISSION,
            reason="DEMO: the tender says to bid through SAP Ariba. The system never signs in to a portal.",
            raised_by="demo-seed",
        )  # fmt: skip

    # --- 3. a tender stopped by a hard stop (security requirement), evaluated for real -------------
    c = await tender("Secure network upgrade", "National Defence", hours=24 * 30,
                     value=420000, naics="517311", sol="DEMO-003")  # fmt: skip
    await db.execute(
        "UPDATE rfps SET description = %s WHERE id = %s",
        ("The contractor must hold a valid Secret facility security clearance.", c["id"]),
    )
    await db.execute(
        "UPDATE tender_documents SET text = %s WHERE rfp_id = %s",
        ("The contractor must hold a valid Secret facility security clearance.", c["id"]),
    )
    from govbid.bidding.service import evaluate_bid

    await evaluate_bid(db, c["id"])

    # --- 4. a draft with a gap, priced, waiting on a person ------------------------------------------
    d = await tender("Cloud migration support", "Transport Canada", hours=24 * 9,
                     value=240000, naics="541512", sol="DEMO-004")  # fmt: skip
    await classify(db, d["id"], label="DIRECT")
    await db.execute(
        "INSERT INTO requirements (rfp_id, section_number, title, description, requirement_type, weight, "
        "category, origin, source_label, source_quote) VALUES "
        "(%s,'M1','Experience','Three years of cloud migration experience.','mandatory',NULL,'technical','manual','DEMO','Three years'),"
        "(%s,'R1','Approach','Describe your migration approach.','rated',30,'technical','manual','DEMO','approach')",
        (d["id"], d["id"]),
    )
    await db.execute(
        "INSERT INTO proposal_sections (rfp_id, section_number, title, content, status, word_count, "
        "blocking, issues) VALUES "
        "(%s,'1','Understanding of the requirement','We will support the migration described in the tender.','draft',10,false,'[]'::jsonb),"
        "(%s,'2','Relevant experience','[NEEDS INPUT: verified past projects for cloud migration]','draft',8,true,"
        '\'[{"code":"needs_input","detail":"No verified past performance record supports this section."}]\'::jsonb)',
        (d["id"], d["id"]),
    )
    await pricing.propose(
        d["id"], [{"rate_card_id": str(rate["id"]), "quantity": 12, "description": "Migration analyst effort"}],
        created_by="demo-seed", db=db,
    )  # fmt: skip
    await force_stage(db, d["id"], "drafting")
    async with db.transaction() as conn:
        await escalations.raise_escalation(
            conn, rfp_id=d["id"], kind=escalations.DRAFT_NEEDS_INPUT,
            reason="DEMO: section 2 needs a verified past project before it can be reviewed.",
            raised_by="demo-seed",
        )  # fmt: skip

    # --- 5. a bid at the final gate (rehearsal: dry-run is on) ----------------------------------------
    e = await tender("Help desk services", "Statistics Canada", hours=24 * 6,
                     value=130000, naics="541519", sol="DEMO-005")  # fmt: skip
    await classify(db, e["id"], label="DIRECT")
    await db.execute(
        "INSERT INTO proposal_sections (rfp_id, section_number, title, content, status, word_count) "
        "VALUES (%s,'1','Approach','We will provide the help desk services described in the tender.','final',12)",
        (e["id"],),
    )
    await pricing.propose(
        e["id"], [{"rate_card_id": str(rate["id"]), "quantity": 20, "description": "Help desk analyst"}],
        created_by="demo-seed", db=db,
    )  # fmt: skip
    await force_stage(db, e["id"], "ready")
    from govbid.orchestrator.engine import BidOrchestrator

    await BidOrchestrator().run_stage(
        str(e["id"])
    )  # assembles the real package and asks for the gate

    # --- 6. an already submitted bid with a recorded acknowledgement ----------------------------------
    f = await tender("Translation services", "Public Services and Procurement Canada", hours=24 * 3,
                     value=60000, naics="541930", sol="DEMO-006")  # fmt: skip
    await classify(db, f["id"], label="DIRECT")
    await force_stage(db, f["id"], "submitted")
    await outcomes.record(
        f["id"], kind="acknowledged", recorded_by=DEV_EMAIL, reference="DEMO-ACK-1",
        note="Buyer's automatic acknowledgement (demo).", db=db,
    )  # fmt: skip

    # --- 7. a tender closing soon ------------------------------------------------------------------------
    g = await tender("Records management audit", "Parks Canada", hours=30, value=45000,
                     naics="541611", sol="DEMO-007")  # fmt: skip
    await classify(db, g["id"], label="DIRECT")
    await force_stage(db, g["id"], "qualified")

    # a few more in the funnel so the lists are not empty
    for i, (t, dpt) in enumerate(
        [("Data analytics platform", "Health Canada"), ("Facility maintenance", "Public Works"),
         ("Security awareness training", "Canada Revenue Agency")], start=8,
    ):  # fmt: skip
        x = await tender(
            t, dpt, hours=24 * (15 + i), value=70000 + i * 5000, naics="541990", sol=f"DEMO-{i:03d}"
        )
        await classify(db, x["id"], label="UNKNOWN", emails=())

    report = await sweep.run(db=db)  # the alerts a real sweep would raise for all of the above
    print(f"seeded 10 demo tenders; the sweep raised {report.notifications} notification(s)")


def app_url(owner_url: str) -> str:
    """The connection the application uses: the unprivileged role, which row-level security binds."""
    from psycopg.conninfo import make_conninfo

    return make_conninfo(owner_url, user="govbid_app", password=APP_ROLE_PASSWORD)


async def prepare(owner_url: str, do_seed: bool) -> None:
    import psycopg

    from govbid.config import get_settings
    from govbid.db import close_db, get_db, open_db
    from govbid.db.migrate import migrate_up
    from govbid.db.scope import platform_scope, tenant_scope
    from govbid.tenancy import platform_auth
    from govbid.tenancy import service as tenants

    await migrate_up(owner_url)  # as the database owner
    with psycopg.connect(
        owner_url, autocommit=True
    ) as c:  # the migration makes the role without a login
        c.execute(f"ALTER ROLE govbid_app LOGIN PASSWORD '{APP_ROLE_PASSWORD}'")  # noqa: S608
    await open_db(app_url(owner_url), min_size=1, max_size=4)
    try:
        db = get_db()
        db.owner_dsn = owner_url  # type: ignore[attr-defined]  # (the seed's stage forcing is test-style setup)
        # The demo business is whichever business the demo owner signs in to: a database made by an older
        # version of this script already has that person, in the business the migration made for them.
        mine = await db.fetch_one("SELECT tenant_id FROM auth_find_user(%s)", (DEV_EMAIL,))
        demo_id = mine["tenant_id"] if mine else None
        if demo_id is None:
            demo_id = (
                await tenants.create_tenant(
                    "demo",
                    "Demo Contracting Corp.",
                    created_by="dev-stack",
                    owner_email=DEV_EMAIL,
                    owner_password=DEV_PASSWORD,
                    db=db,
                )  # fmt: skip
            )["id"]
        if not await db.fetch_one("SELECT 1 FROM auth_find_user(%s)", (OTHER_EMAIL,)):
            await tenants.create_tenant(
                "other-demo", "Other Demo Services Ltd.", created_by="dev-stack",
                owner_email=OTHER_EMAIL, owner_password=DEV_PASSWORD, db=db,
            )  # fmt: skip
        with platform_scope():
            if not await db.fetch_val("SELECT count(*) FROM platform_users"):
                await platform_auth.create_staff(STAFF_EMAIL, DEV_PASSWORD, db=db)
        if do_seed:
            with tenant_scope(demo_id):
                await seed()
    finally:
        await close_db()
    get_settings.cache_clear()


def credential_key() -> str:
    """A throwaway encryption key for the demo mailbox passwords, kept so a restart can still read them."""
    from cryptography.fernet import Fernet

    path = DATA / "credential.key"
    if not path.exists():
        DATA.mkdir(parents=True, exist_ok=True)
        path.write_text(Fernet.generate_key().decode(), encoding="utf-8")
    return path.read_text(encoding="utf-8").strip()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--no-seed", action="store_true")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    if os.environ.get("DATABASE_URL"):
        print(
            "refusing to run: DATABASE_URL is set. This script only ever uses its own local database."
        )
        return 2
    sys.path.insert(0, str(ROOT))
    url = start_postgres(args.reset)
    os.environ["DATABASE_URL"] = app_url(url)
    os.environ["DATABASE_MIGRATION_URL"] = url
    os.environ["SESSION_COOKIE_SECURE"] = "false"  # plain http on localhost; production keeps it on
    os.environ["CREDENTIAL_ENCRYPTION_KEY"] = credential_key()
    os.environ["APP_ENV"] = "development"
    # Nothing real is reachable here, and the printed accounts have only a password: an owner may sign in with it.
    # (A person who sets up a second factor is still asked for it. The browser suite and the container stack do NOT
    # waive this: they run as production does.)
    os.environ["MFA_ALLOW_UNENROLLED"] = "true"
    os.environ["DOCUMENT_STORE_DIR"] = str(DATA / "documents")
    os.environ.setdefault("CORS_ORIGINS", "http://localhost:3000")
    # a worker in this process so the queue moves; it can still do nothing without a model and a budget
    os.environ["WORKER_ENABLED"] = "true"
    import govbid.db  # noqa: F401  (sets the event-loop policy psycopg needs on Windows, before any loop runs)
    from govbid.config import get_settings

    get_settings.cache_clear()
    asyncio.run(prepare(url, not args.no_seed))
    print(
        f"\n  GovBid dev stack: http://127.0.0.1:{args.port}   password for all accounts: {DEV_PASSWORD}"
    )
    print(f"    business owner: {DEV_EMAIL}   (the demo business, with the seeded tenders)")
    print(f"    other business: {OTHER_EMAIL}   (a second business: it sees none of the above)")
    print(f"    platform staff: {STAFF_EMAIL}   (sign in at /platform)\n")
    import uvicorn

    # our own asyncio.run, so the selector-loop policy set above applies (uvicorn.run would pick its own loop)
    config = uvicorn.Config(
        "govbid.main:app", host="127.0.0.1", port=args.port, log_level="warning", loop="none"
    )
    asyncio.run(uvicorn.Server(config).serve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
