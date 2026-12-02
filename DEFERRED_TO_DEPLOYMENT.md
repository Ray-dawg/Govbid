# DEFERRED TO DEPLOYMENT (superseded)

This single checklist was written when GovBid had one operator. With multi-tenancy (Phase 9M) the work splits by who
does it, and this file is replaced by two documents:

| Document | For | Contents |
|---|---|---|
| [`PLATFORM_OPERATOR_CHECKLIST.md`](PLATFORM_OPERATOR_CHECKLIST.md) | the operator of the service | database and roles, keys, model, the platform kill switch and budget ceiling, the migration of existing data, legal and policy decisions, the shared pipeline, things to verify on real systems, the order of the first supervised run |
| [`TENANT_ONBOARDING_CHECKLIST.md`](TENANT_ONBOARDING_CHECKLIST.md) | each business | legal name, verified facts and rate card, scope settings, budgets and dry-run, its own mailbox and alerts, its first supervised run |

Every question in `OPEN_QUESTIONS.md` is marked **PLATFORM** (the owner decides once), **TENANT** (each business
decides; it is a setting or its own data, with a safe default) or **OBSOLETE**, and the two checklists cite the
questions by number. Nothing was dropped: each row of the old Parts 1 to 8 and of "Decisions I made during Phase 9"
is in one of them (or is obsolete, such as the session-transport decision, answered by the cookie and CSRF design).

Do not add new items here.
