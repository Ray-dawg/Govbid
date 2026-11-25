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
| `API_KEY` | Interim shared key sent as `X-API-Key`. If unset the API is open (development only). Replaced by users and roles in Phase 1. |
| `SCHEDULER_ENABLED` | Default `false`. |
| `COST_MULTIPLIER` | Interim pricing assumption, removed in Phase 6. |

Database tooling:

```bash
python -m govbid.db.migrate up       # apply pending migrations, then idempotent reference seeds
python -m govbid.db.migrate status   # applied / pending / DRIFT per migration
```

Migrations are forward-only; an applied migration that is later edited is reported as `DRIFT`
and the runner refuses to continue.
