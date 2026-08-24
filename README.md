# GovBid AI

AI-powered government bid management platform for Canadian federal procurement. GovBid AI automates the discovery, qualification, decomposition, and drafting of responses to government RFPs sourced from CanadaBuys.

## Architecture Overview

```
┌─────────────┐     ┌──────────────────┐     ┌───────────┐
│  Next.js UI  │────▶│  FastAPI Backend  │────▶│  Supabase │
└─────────────┘     └────────┬─────────┘     └───────────┘
                             │
                    ┌────────▼─────────┐
                    │   Orchestrator    │
                    └────────┬─────────┘
          ┌──────────────────┼──────────────────┐
          ▼                  ▼                  ▼
   ┌────────────┐    ┌────────────┐     ┌────────────┐
   │  8 Agents  │    │ Anthropic  │     │  Tools     │
   │ (AI tasks) │    │ Claude API │     │ (scraping) │
   └────────────┘    └────────────┘     └────────────┘
```

**Stack:** FastAPI + Anthropic SDK + Supabase + 8 specialised AI agents + orchestrator

### Agent Pipeline

Bids progress through seven stages managed by dedicated agents:

| Stage | Agent | Purpose |
|---|---|---|
| Discovered | Ingestion | Scrapes CanadaBuys, creates new bid records |
| Qualified | Qualification | Scores fit against company profile |
| Decomposition | Decomposer | Breaks RFP into mandatory/rated criteria |
| Drafting | Writer + Pricing | Generates narrative sections and cost tables |
| Review | Compliance + Architecture | Validates compliance matrix and solution design |
| Ready | Copilot | Interactive Q&A for final polish |
| Submitted | Award Intel | Post-submission tracking and debrief analysis |

## Quick Start

```bash
# 1. Clone the repository
git clone https://github.com/your-org/govbid-ai.git
cd govbid-ai

# 2. Create a virtual environment
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Configure environment
cp .env.example .env
# Edit .env with your Supabase and Anthropic keys

# 5. Run the API server
uvicorn govbid.main:app --reload
```

The API will be available at `http://localhost:8000`. Interactive docs at `http://localhost:8000/docs`.

## Development Commands

```bash
# Start dev server with hot reload
uvicorn govbid.main:app --host 0.0.0.0 --port 8000 --reload

# Run tests
pytest --tb=short -q

# Run tests with coverage
pytest --cov=govbid --cov-report=term-missing

# Lint
ruff check .

# Auto-format
ruff format .

# Docker (local)
docker compose up --build
```

## Directory Structure

```
.
├── govbid/
│   ├── main.py              # FastAPI application entrypoint
│   ├── config.py             # Pydantic settings (env vars)
│   ├── agents/               # 8 AI agents
│   │   ├── base.py           # Base agent class
│   │   ├── ingestion.py      # CanadaBuys scraper
│   │   ├── qualification.py  # Bid-fit scoring
│   │   ├── decomposer.py     # RFP criteria extraction
│   │   ├── writer.py         # Narrative generation
│   │   ├── pricing.py        # Cost-table builder
│   │   ├── compliance.py     # Compliance matrix checker
│   │   ├── architecture.py   # Solution design agent
│   │   ├── copilot.py        # Interactive Q&A agent
│   │   └── award_intel.py    # Post-submission tracking
│   ├── orchestrator/         # Agent pipeline orchestrator
│   ├── api/                  # FastAPI route modules
│   │   ├── routes_bids.py    # Bid CRUD endpoints
│   │   ├── routes_copilot.py # Copilot chat endpoints
│   │   └── routes_approvals.py
│   ├── models/               # Pydantic data models
│   ├── services/             # Business logic layer
│   ├── supabase/             # Database client and queries
│   ├── tools/                # Shared utilities (scraping, PDF)
│   ├── prompts/              # Agent prompt templates
│   ├── tests/                # Pytest test suite
│   └── docs/                 # Internal documentation
├── frontend/                 # Next.js dashboard (see frontend/README)
├── shared/                   # Shared types / contracts
├── requirements.txt          # Python dependencies
├── Dockerfile                # Multi-stage production build
├── docker-compose.yml        # Local development setup
├── .env.example              # Environment variable template
└── .github/workflows/        # CI/CD pipelines
```

## API Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/bids` | List all bids with optional stage/priority filters |
| `GET` | `/api/bids/{id}` | Get bid details |
| `POST` | `/api/bids` | Create a new bid |
| `PATCH` | `/api/bids/{id}` | Update bid fields or advance stage |
| `DELETE` | `/api/bids/{id}` | Archive a bid |
| `POST` | `/api/bids/{id}/qualify` | Run qualification agent |
| `POST` | `/api/bids/{id}/decompose` | Run decomposition agent |
| `POST` | `/api/bids/{id}/draft` | Run writer + pricing agents |
| `POST` | `/api/bids/{id}/review` | Run compliance + architecture agents |
| `POST` | `/api/copilot/chat` | Send a message to the copilot agent |
| `GET` | `/api/copilot/history/{bid_id}` | Get copilot chat history for a bid |
| `POST` | `/api/approvals` | Create a stage-gate approval |
| `PATCH` | `/api/approvals/{id}` | Approve or reject |

## Deployment

### Docker

```bash
docker build -t govbid-ai .
docker run -p 8000:8000 --env-file .env govbid-ai
```

### Railway

The repository includes a GitHub Actions workflow (`.github/workflows/deploy.yml`) that auto-deploys to Railway on pushes to `main`.

1. Create a Railway project and link a service.
2. Add `RAILWAY_TOKEN` to your GitHub repository secrets.
3. Push to `main` -- the deploy workflow handles the rest.

### Render / Fly.io

Both platforms support Dockerfiles natively:

- **Render:** Create a new Web Service, point it at the repo, set the Docker build path to `.`, and configure env vars in the dashboard.
- **Fly.io:** Run `fly launch` from the repo root, then `fly deploy`.

## Environment Variables

See [`.env.example`](.env.example) for the full template and [`govbid/docs/env.md`](govbid/docs/env.md) for detailed descriptions of each variable.

## License

Proprietary. All rights reserved.
