"""Assembling the bid package and getting it to the buyer (Phase 7: W13, W14).

The shape of it, and the rules that do not bend:

  * ``package``   builds the bid from FINAL, human-approved content only, checks it (names, formats,
                  sizes, page limit, forms) and stores it versioned and append-only;
  * ``plan``      works out HOW it would go: the channel, the one destination the tender names, and
                  whether the owner's settings would let it go without a person;
  * ``service``   the single place a package is released. It re-checks everything at the moment of
                  release (kill switch, dry-run, the approval, the live artifact, the closing time)
                  and only then hands an unforgeable ``Authorization`` to an adapter;
  * ``adapters``  email (SMTP to the one address the tender names), manual (a person submits it; used
                  for Ariba, Connect, any portal, post) and the dry-run rehearsal.

There is NO adapter for SAP Ariba, Canada Post Connect or any other portal, and there never will be one
that signs in: those tenders go to a person with the finished package (OPEN_QUESTIONS 61).
"""

EMAIL = "email"
MANUAL = "manual"
CHANNELS = (EMAIL, MANUAL)

DRY_RUN = "dry_run"
LIVE = "live"
MODES = (DRY_RUN, LIVE)

POLICY_ACTOR = "policy:unattended-release"
