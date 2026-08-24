# Environment Variables

All configuration is handled through environment variables. Copy `.env.example` to `.env` in the project root and fill in real values before running the application.

## Supabase

| Variable | Required | Description |
|---|---|---|
| `SUPABASE_URL` | Yes | Your Supabase project URL (e.g. `https://xxx.supabase.co`). Used for all database and storage operations. |
| `SUPABASE_ANON_KEY` | Yes | Supabase anonymous/public key. Used for client-level access with Row Level Security. |
| `SUPABASE_SERVICE_KEY` | Yes | Supabase service-role key. Bypasses RLS; used only on the server side for admin operations (scraper writes, migrations). Keep secret. |

## AI / LLM

| Variable | Required | Description |
|---|---|---|
| `ANTHROPIC_API_KEY` | Yes | Anthropic API key (`sk-ant-...`). Powers all 8 agents (qualification, decomposition, compliance, pricing, writer, copilot, architecture, award intel). |
| `EMBEDDING_MODEL` | No | Embedding model identifier. Defaults to `voyage-3`. Used for semantic search over bid documents. |

## Scraping

| Variable | Required | Description |
|---|---|---|
| `CANADABUYS_BASE_URL` | No | Base URL for the CanadaBuys procurement portal. Defaults to `https://canadabuys.canada.ca`. The ingestion agent scrapes new tender listings from this site. |

## Frontend / CORS

| Variable | Required | Description |
|---|---|---|
| `CORS_ORIGINS` | No | Comma-separated list of allowed CORS origins (e.g. `https://app.govbid.ai,http://localhost:3000`). Defaults to `*` in development. |

## API Security

| Variable | Required | Description |
|---|---|---|
| `API_KEY` | Yes | Shared secret sent by the frontend in the `X-API-Key` header. Protects all API routes from unauthorized access. |

## Application

| Variable | Required | Description |
|---|---|---|
| `APP_ENV` | No | Runtime environment: `development`, `test`, or `production`. Controls log verbosity and debug features. Defaults to `development`. |
| `LOG_LEVEL` | No | Python logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`). Defaults to `INFO`. |
| `SCHEDULER_ENABLED` | No | Set to `true` to enable the APScheduler background jobs (periodic scraping, stale-bid alerts). Defaults to `true`. Disable in test environments. |
