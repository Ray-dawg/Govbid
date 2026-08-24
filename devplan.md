__GovBid AI__

Parallel Development Plan

Pure Python Architecture

__No n8n  ·  No VPS Lock\-in  ·  v0 Frontend  ·  All Code__

__TEAM A__

__TEAM B__

__TEAM C__

__TEAM D__

Core
Services

Data Layer
& Intelligence

Agent Engine
& Orchestration

API, Integration
& Testing

__22 agents__

__22 agents__

__24 agents__

__24 agents__

4 Claude Code Sessions  ·  92 Sub\-Agents  ·  4\-Week Sprint

Version 3\.0  |  February 2026  |  CONFIDENTIAL

# 1\. How This Plan Works

Four parallel Claude Code sessions\. Each session is one team\. Every team writes pure Python code — no GUI tools, no config files, no workflow editors\. The frontend is handled separately by Vercel v0\.

__What Changed from v2__

n8n is gone — replaced by Python orchestrator \+ agent classes\. VPS is gone — replaced by container deployment \(Railway/Render/Fly\.io\)\. Frontend team is gone — v0 generates the React app\. The old Team C \(n8n workflows\) is now the Agent Engine team writing Python classes\. The old Team D \(frontend\) is now the API & Integration team wiring everything together\.

## 1\.1 Team Restructure

__Team__

__v2 Role \(old\)__

__v3 Role \(new\)__

__Why Changed__

Team A

Infrastructure & Python Services

Core Services

Same mission\. Still builds PDF, embedding, pricing, assembly, scraping services\.

Team B

Data Layer & Intelligence

Data Layer & Intelligence

Unchanged\. Supabase schema, migrations, scrapers, award data pipeline\.

Team C

n8n Agent Workflows

Agent Engine & Orchestration

Was building n8n JSON blobs\. Now builds Python agent classes \+ state machine orchestrator\.

Team D

Frontend & UI

API, Integration & Testing

v0 handles frontend\. Team D now builds FastAPI routes, Copilot API, approval endpoints, CI/CD, E2E testing\.

## 1\.2 Directory Ownership

__Directory__

__Owner__

__Contents__

govbid/services/

Team A

pdf\_service\.py, embed\_service\.py, pricing\_service\.py, scraper\_service\.py, assembly\_service\.py

govbid/tools/

Team A

pdf\_tools\.py, embed\_tools\.py, pricing\_tools\.py, assembly\_tools\.py \(tool schemas \+ executors\)

govbid/supabase/

Team B

migrations/, seed/, validation scripts

data\-pipeline/

Team B

scrapers/, normalizers/, embeddings/, analytics/

govbid/agents/

Team C

base\.py \+ 8 agent classes \(ingestion\.py through compliance\.py\)

govbid/orchestrator/

Team C

engine\.py \(state machine\), scheduler\.py, hitl\.py

govbid/prompts/

Team C

8 agent system prompts \+ copilot prompt

govbid/api/

Team D

routes\_bids\.py, routes\_approvals\.py, routes\_copilot\.py, routes\_ingest\.py, routes\_health\.py

govbid/main\.py

Team D

FastAPI app entry, middleware, CORS, startup events

govbid/models/

Team D

schemas\.py \(Pydantic\), enums\.py

govbid/tests/

Team D

test\_agents\.py, test\_services\.py, test\_orchestrator\.py, test\_api\.py, conftest\.py

govbid/config\.py

Team D

Env vars, Supabase client init, Anthropic client init

Dockerfile

Team D

Container build

\.github/workflows/

Team D

CI/CD pipelines

/shared/contracts/

All

Pydantic models are the shared contracts \(govbid/models/\)

## 1\.3 Git Branch Strategy

__Branch__

__Owner__

__Convention__

main

Release Lead

Tagged releases only

develop

All

Integration branch, merge target at phase gates

team\-a/phase\-N/feature

Team A

e\.g\., team\-a/phase\-1/pdf\-service

team\-b/phase\-N/feature

Team B

e\.g\., team\-b/phase\-1/core\-schema

team\-c/phase\-N/feature

Team C

e\.g\., team\-c/phase\-2/writer\-agent

team\-d/phase\-N/feature

Team D

e\.g\., team\-d/phase\-1/fastapi\-scaffold

# 2\. Claude Code Session Prompts

Copy\-paste into each Claude Code window\. Update phase, day, and tasks as you progress\.

## 2\.1 Team A — Core Services

__TEAM A SESSION PROMPT__

You are Team A — the Core Services team for GovBid AI\.

PROJECT: Python\-based AI system for Canadian government procurement\.
STACK: Python 3\.12\+, FastAPI, Anthropic SDK, Supabase, pymupdf, pdfplumber, pandas, scipy\.

YOU OWN:
\- govbid/services/ \(pdf, embedding, pricing, scraper, assembly\)
\- govbid/tools/ \(tool schemas \+ executor functions for agents\)

DO NOT MODIFY: govbid/agents/, govbid/orchestrator/, govbid/api/, govbid/supabase/

Your services are called DIRECTLY by agent tools as Python imports — no HTTP between services\.
Your tools define Anthropic tool\-use JSON schemas \+ Python executor functions\.

CURRENT PHASE: \[Phase N\], Day \[N\]
TASKS:
1\. \[from phase table\]
2\. \[from phase table\]

All code: type hints, docstrings, async where I/O bound, Pydantic models for inputs/outputs\.
Branch: team\-a/phase\-\[N\]/\[feature\]

## 2\.2 Team B — Data Layer

__TEAM B SESSION PROMPT__

You are Team B — the Data Layer & Intelligence team for GovBid AI\.

PROJECT: Python\-based AI system for Canadian government procurement\.
STACK: Supabase \(Postgres \+ pgvector\), Python scrapers, data pipeline\.

YOU OWN:
\- govbid/supabase/ \(migrations/, seed/\)
\- data\-pipeline/ \(scrapers, normalizers, embedding generators, analytics\)

DO NOT MODIFY: govbid/services/, govbid/agents/, govbid/api/

Your schema must match the Pydantic models in govbid/models/schemas\.py\.
15\+ tables: rfps, requirements, proposal\_sections, pricing\_models, compliance\_checklists, bid\_state, awards, award\_line\_items, buyer\_profiles, price\_benchmarks \(materialized\), vendor\_intelligence, agent\_logs, approval\_queue, templates, company\_profile\.

CURRENT PHASE: \[Phase N\], Day \[N\]
TASKS:
1\. \[from phase table\]
2\. \[from phase table\]

Migration naming: NNN\_description\.sql\. Always enable RLS\. Include comments\.
Branch: team\-b/phase\-\[N\]/\[feature\]

## 2\.3 Team C — Agent Engine

__TEAM C SESSION PROMPT__

You are Team C — the Agent Engine & Orchestration team for GovBid AI\.

PROJECT: Python\-based AI system for Canadian government procurement\.
STACK: Python, Anthropic SDK \(direct, no LangChain\), Supabase\.

YOU OWN:
\- govbid/agents/ \(base\.py \+ 8 agent classes\)
\- govbid/orchestrator/ \(engine\.py, scheduler\.py, hitl\.py\)
\- govbid/prompts/ \(system prompts for each agent\)

DO NOT MODIFY: govbid/services/, govbid/api/, govbid/supabase/

ARCHITECTURE: Each agent inherits BaseAgent\. BaseAgent handles:
\- Loading system prompt from govbid/prompts/
\- Calling Anthropic messages API with tool\-use
\- Executing tool calls by dispatching to govbid/tools/
\- Logging to agent\_logs via Supabase
\- Returning structured AgentResult

Agents: IngestionAgent, AwardIntelAgent, QualificationAgent, DecomposerAgent, PricingAgent, ArchitectureAgent, WriterAgent, ComplianceAgent

Orchestrator: Python state machine\. Routes bids through 7 stages\. Calls agent\.run\(\) for each transition\. HITL gates write to approval\_queue and pause\.

CURRENT PHASE: \[Phase N\], Day \[N\]
TASKS:
1\. \[from phase table\]

Branch: team\-c/phase\-\[N\]/\[feature\]

## 2\.4 Team D — API & Integration

__TEAM D SESSION PROMPT__

You are Team D — the API, Integration & Testing team for GovBid AI\.

PROJECT: Python\-based AI system for Canadian government procurement\.
STACK: FastAPI, Pydantic, pytest, Docker, GitHub Actions\.

YOU OWN:
\- govbid/main\.py \(FastAPI app entry point\)
\- govbid/api/ \(all route files\)
\- govbid/models/ \(Pydantic schemas, enums\)
\- govbid/config\.py \(env vars, client init\)
\- govbid/tests/ \(all tests\)
\- Dockerfile, docker\-compose\.yml, \.github/workflows/, requirements\.txt

DO NOT MODIFY: govbid/agents/, govbid/services/, govbid/supabase/

Your API endpoints are called by the v0\-generated React frontend\.
Endpoints: /api/bids, /api/approvals, /api/copilot/chat, /api/activity, /api/analytics, /api/health

The Copilot chat endpoint calls the CopilotAgent \(from Team C\) and streams the response\.
Approval endpoints update the approval\_queue table, which the orchestrator polls\.

CURRENT PHASE: \[Phase N\], Day \[N\]
TASKS:
1\. \[from phase table\]

Branch: team\-d/phase\-\[N\]/\[feature\]

# 3\. Team Rosters \(92 Sub\-Agents\)

## 3\.1 Team A — Core Services \(22 Agents\)

__TEAM A__  |  Window 1  |  govbid/services/ \+ govbid/tools/

__\#__

__Sub\-Agent__

__Role__

__Produces__

A1

PDF Extract Agent

Build pdf\_service\.extract\_text\(\) with pymupdf

pdf\_service\.py

A2

PDF Table Agent

Build pdf\_service\.extract\_tables\(\) with pdfplumber

table extraction in pdf\_service\.py

A3

PDF Chunker Agent

Build pdf\_service\.chunk\_document\(\) with section\-aware splitting

chunking logic in pdf\_service\.py

A4

PDF Tool Schema Agent

Define Anthropic tool schemas for pdf\_extract, pdf\_tables, pdf\_chunk

pdf\_tools\.py \(schemas\)

A5

PDF Tool Executor Agent

Implement tool executor functions that call pdf\_service

pdf\_tools\.py \(executors\)

A6

Embed Generate Agent

Build embed\_service\.generate\_embedding\(\) with Anthropic/OpenAI SDK

embed\_service\.py

A7

Embed Batch Agent

Build embed\_service\.batch\_embed\(\) with async batching

batch logic in embed\_service\.py

A8

Embed Search Agent

Build embed\_service\.similarity\_search\(\) with pgvector queries

search logic in embed\_service\.py

A9

Embed Tool Agent

Define tool schemas \+ executors for embedding operations

embed\_tools\.py

A10

Pricing Benchmark Agent

Build pricing\_service\.compute\_benchmarks\(\) with scipy percentiles

pricing\_service\.py

A11

Pricing Model Agent

Build pricing\_service\.build\_pricing\_model\(\) with margin analysis

model logic in pricing\_service\.py

A12

Pricing Inflation Agent

Build pricing\_service\.adjust\_inflation\(\) with Bank of Canada CPI

inflation logic in pricing\_service\.py

A13

Pricing Compare Agent

Build pricing\_service\.compare\_pricing\(\) for positioning analysis

compare logic in pricing\_service\.py

A14

Pricing Tool Agent

Define tool schemas \+ executors for all pricing operations

pricing\_tools\.py

A15

Scraper CanadaBuys Agent

Build scraper\_service\.scrape\_canadabuys\(\) with aiohttp

scraper\_service\.py

A16

Scraper PSPC Agent

Build scraper\_service\.scrape\_pspc\_awards\(\) for award data

award scraping in scraper\_service\.py

A17

Scraper Normalize Agent

Build scraper\_service\.normalize\_award\(\) for canonical schema

normalizer in scraper\_service\.py

A18

Assembly Proposal Agent

Build assembly\_service\.assemble\_proposal\(\) with python\-docx

assembly\_service\.py

A19

Assembly Matrix Agent

Build assembly\_service\.generate\_compliance\_matrix\(\) with openpyxl

matrix logic in assembly\_service\.py

A20

Assembly Tool Agent

Define tool schemas \+ executors for assembly operations

assembly\_tools\.py

A21

Supabase Tool Agent

Define shared Supabase tool schemas \(query, insert, update, search\)

supabase\_tools\.py

A22

Service Test Agent

Write pytest tests for all services with mocked dependencies

tests/test\_services\.py

## 3\.2 Team B — Data Layer & Intelligence \(22 Agents\)

__TEAM B__  |  Window 2  |  govbid/supabase/ \+ data\-pipeline/

__\#__

__Sub\-Agent__

__Role__

__Produces__

B1

Core Schema Agent

Create rfps, requirements, proposal\_sections, pricing\_models, compliance\_checklists, bid\_state

001\_core\_schema\.sql

B2

Award Schema Agent

Create awards, award\_line\_items, buyer\_profiles, vendor\_intelligence

002\_awards\_schema\.sql

B3

System Schema Agent

Create agent\_logs, approval\_queue, templates, company\_profile

003\_system\_schema\.sql

B4

pgvector Setup Agent

Enable pgvector, add embedding columns, create HNSW indexes

004\_pgvector\.sql

B5

RLS Policy Agent

Row Level Security policies for all tables

005\_rls\_policies\.sql

B6

Materialized View Agent

price\_benchmarks materialized view \+ refresh function

006\_views\.sql

B7

Function Agent

Postgres functions: search\_similar\(\), refresh\_benchmarks\(\), advance\_stage\(\)

007\_functions\.sql

B8

Trigger Agent

DB triggers for audit logging, state change notifications

008\_triggers\.sql

B9

Realtime Config Agent

Enable Supabase Realtime on bid\_state \+ approval\_queue

009\_realtime\.sql

B10

Seed Data Agent

Seed company\_profile, certifications, NAICS reference data

seed/company\.sql

B11

PSPC Scraper Agent

Python scraper for PSPC Proactive Disclosure awards

scrapers/pspc\_scraper\.py

B12

CanadaBuys Scraper Agent

Scraper for CanadaBuys award notices

scrapers/canadabuys\.py

B13

Award Normalizer Agent

Normalize scraped data, deduplication, validation

normalizers/award\_norm\.py

B14

Embedding Generator Agent

Generate \+ store embeddings for all awards in pgvector

embeddings/generate\.py

B15

Buyer Profile Agent

Aggregate department buying profiles from award data

analytics/buyer\_profiles\.py

B16

Vendor Intel Agent

Aggregate vendor profiles: win rates, specializations

analytics/vendor\_intel\.py

B17

Benchmark Agent

Calculate percentile pricing by NAICS \+ labour category

analytics/benchmarks\.py

B18

Template Library Agent

Create 40\+ proposal section templates with embeddings

seed/templates/

B19

Past Performance Agent

Seed past performance narratives, embedded for search

seed/past\_performance/

B20

Validation Agent

Data integrity scripts: FK checks, orphans, embedding gaps

validation/

B21

Migration Runner Agent

Migration order, rollback scripts, documentation

migrate\.sh

B22

Data Pipeline Test Agent

Tests for scrapers, normalizers, embedding generators

tests/test\_pipeline\.py

## 3\.3 Team C — Agent Engine & Orchestration \(24 Agents\)

__TEAM C__  |  Window 3  |  govbid/agents/ \+ govbid/orchestrator/ \+ govbid/prompts/

__\#__

__Sub\-Agent__

__Role__

__Produces__

C1

BaseAgent Builder

Build BaseAgent class: Claude API loop, tool dispatch, logging, error handling

agents/base\.py

C2

Tool Dispatcher

Build tool execution dispatcher: maps tool names to executor functions

agents/base\.py \(dispatch logic\)

C3

Ingestion Agent Builder

Build IngestionAgent: scrape \+ PDF extract \+ normalize \+ store

agents/ingestion\.py

C4

Award Intel Agent Builder

Build AwardIntelAgent: query awards \+ semantic search \+ build profile

agents/award\_intel\.py

C5

Qualification Agent Builder

Build QualificationAgent: analyze RFP \+ score \+ Go/No\-Go \+ HITL gate

agents/qualification\.py

C6

Decomposer Agent Builder

Build DecomposerAgent: PDF chunks \+ extract requirements \+ classify

agents/decomposer\.py

C7

Pricing Agent Builder

Build PricingAgent: call pricing tools \+ build model \+ recommend range

agents/pricing\.py

C8

Architecture Agent Builder

Build ArchitectureAgent: requirements \+ eval criteria \+ design outline

agents/architecture\.py

C9

Writer Agent Builder

Build WriterAgent: section loop \+ semantic retrieval \+ draft each section

agents/writer\.py

C10

Compliance Agent Builder

Build ComplianceAgent: cross\-reference \+ validate \+ flag \+ HITL gate

agents/compliance\.py

C11

Copilot Agent Builder

Build CopilotAgent: chat interface with all Supabase query tools

agents/copilot\.py

C12

Orchestrator Engine

Build state machine: valid transitions, agent routing, stage advancement

orchestrator/engine\.py

C13

HITL Manager

Build approval\_queue writer \+ poller \+ resume logic

orchestrator/hitl\.py

C14

Scheduler Agent

Build APScheduler setup: ingestion cron, award refresh, benchmark refresh, approval poll

orchestrator/scheduler\.py

C15

Prompt: Ingestion

Write system prompt for IngestionAgent

prompts/ingestion\.md

C16

Prompt: Qualification

Write system prompt for QualificationAgent

prompts/qualification\.md

C17

Prompt: Decomposer

Write system prompt for DecomposerAgent

prompts/decomposer\.md

C18

Prompt: Pricing

Write system prompt for PricingAgent

prompts/pricing\.md

C19

Prompt: Architecture \+ Writer

Write system prompts for Architecture \+ Writer agents

prompts/architecture\.md, writer\.md

C20

Prompt: Compliance \+ Copilot

Write system prompts for Compliance \+ Copilot

prompts/compliance\.md, copilot\.md

C21

Agent Result Models

Define AgentResult, QualificationResult, ComplianceResult Pydantic models

Shared with Team D via models/

C22

Agent Error Handler

Build retry logic, error classification, graceful degradation

Error handling in base\.py

C23

Agent Test Agent

Write pytest tests for all agents with mocked Claude responses

tests/test\_agents\.py

C24

Orchestrator Test Agent

Write state machine tests, HITL flow tests, scheduling tests

tests/test\_orchestrator\.py

## 3\.4 Team D — API, Integration & Testing \(24 Agents\)

__TEAM D__  |  Window 4  |  govbid/api/ \+ govbid/main\.py \+ govbid/models/ \+ govbid/tests/ \+ infra

__\#__

__Sub\-Agent__

__Role__

__Produces__

D1

FastAPI Scaffold Agent

Build main\.py: app init, middleware \(CORS, logging, error handling\), lifespan events

main\.py

D2

Config Agent

Build config\.py: env var loading, Supabase client, Anthropic client, settings

config\.py

D3

Pydantic Schema Agent

Build all Pydantic models: Bid, Requirement, ProposalSection, Award, etc\.

models/schemas\.py

D4

Enum Agent

Build enums: PipelineStage, Priority, RequirementType, ApprovalStatus

models/enums\.py

D5

Bids Route Agent

Build /api/bids endpoints: list, get, advance, filter by stage/dept/priority

api/routes\_bids\.py

D6

Approval Route Agent

Build /api/approvals: list pending, approve, reject → updates approval\_queue

api/routes\_approvals\.py

D7

Copilot Route Agent

Build /api/copilot/chat: receives message, calls CopilotAgent, streams response

api/routes\_copilot\.py

D8

Ingest Route Agent

Build /api/bids/ingest: PDF upload, triggers IngestionAgent

api/routes\_ingest\.py

D9

Activity Route Agent

Build /api/activity: query agent\_logs with filters

api/routes\_activity\.py

D10

Analytics Route Agent

Build /api/analytics: aggregated pipeline stats, department breakdown

api/routes\_analytics\.py

D11

Health Route Agent

Build /api/health: service status, version, uptime, Supabase connectivity

api/routes\_health\.py

D12

Auth Middleware Agent

Build API key auth middleware, rate limiting with slowapi

middleware in main\.py

D13

CORS Agent

Configure CORS for frontend domain, handle preflight

CORS in main\.py

D14

Dockerfile Agent

Build multi\-stage Dockerfile: Python 3\.12 slim, requirements, uvicorn

Dockerfile

D15

Docker Compose Agent

Build docker\-compose\.yml for local development

docker\-compose\.yml

D16

Requirements Agent

Build requirements\.txt with pinned versions for all dependencies

requirements\.txt

D17

CI Pipeline Agent

Build GitHub Actions: lint \(ruff\), test \(pytest\), build \(docker\), deploy

ci\.yml

D18

CD Pipeline Agent

Build deploy workflow: push to Railway/Render on merge to main

deploy\.yml

D19

API Test Agent

Write pytest tests for all API endpoints with TestClient

tests/test\_api\.py

D20

E2E Test Agent

Write end\-to\-end pipeline test: ingest → qualify → approve → draft

tests/test\_e2e\.py

D21

Conftest Agent

Build test fixtures: mock Supabase, mock Claude, sample data

tests/conftest\.py

D22

Monitoring Agent

Build structured logging, error tracking, request timing middleware

logging in main\.py

D23

Env Template Agent

Build \.env\.example, document all required environment variables

\.env\.example, docs/env\.md

D24

README Agent

Build comprehensive README: setup, development, testing, deployment

README\.md

# 4\. Phased Execution

All 4 teams run simultaneously\. No team is blocked by GUI tools or external services\. Everything is pure code that Claude Code can build, test, and iterate on\.

## Phase 1: Foundation \(Days 1–7\)

__Goal: __Pydantic models defined, Supabase schema live, core services built, BaseAgent working, FastAPI serving endpoints, Docker container runs\.

__Demo: __POST a PDF to /api/bids/ingest → IngestionAgent processes it → GET /api/bids returns the normalized RFP\.

### Team A — Days 1–7

__Day__

__Agents__

__Task__

__Deliverable__

1–2

A1, A2, A3

Build complete pdf\_service: extract, tables, chunk

pdf\_service\.py with all 3 functions tested

2–3

A4, A5

Define PDF tool schemas \+ executor functions

pdf\_tools\.py complete

3–4

A6, A7, A8

Build embed\_service: generate, batch, similarity\_search

embed\_service\.py working with pgvector

4–5

A9

Define embedding tool schemas \+ executors

embed\_tools\.py complete

5–6

A21

Define shared Supabase tool schemas \(query, insert, update\)

supabase\_tools\.py complete

6–7

A22

Write tests for all Phase 1 services and tools

tests pass for pdf \+ embed \+ supabase tools

### Team B — Days 1–7

__Day__

__Agents__

__Task__

__Deliverable__

1

B1

Core schema: rfps, requirements, proposal\_sections, bid\_state, pricing, checklists

Migration 001 applied

1–2

B2

Award tables: awards, line\_items, benchmarks, vendor\_intel

Migration 002 applied

2

B3

System tables: agent\_logs, approval\_queue, templates, company\_profile

Migration 003 applied

2–3

B4, B9

pgvector \+ HNSW indexes \+ Realtime config

Migrations 004, 009 applied

3–4

B5, B6, B7, B8

RLS policies, views, functions, triggers

All supporting migrations applied

4–5

B10

Seed company profile \+ NAICS reference data

Seed data in DB

5–6

B11, B12

Build PSPC \+ CanadaBuys scrapers \(test on 10 records\)

Scrapers functional

6–7

B18

Create initial 10 proposal templates with embeddings

Templates in DB, embedded

### Team C — Days 1–7

__Day__

__Agents__

__Task__

__Deliverable__

1–2

C1, C2

Build BaseAgent class with Claude API loop \+ tool dispatch

agents/base\.py complete

2–3

C21

Define AgentResult Pydantic models, coordinate with Team D

Agent result types in models/

3–4

C15, C16, C17, C18, C19, C20

Write all 8 agent system prompts \+ copilot prompt

prompts/ directory complete

4–5

C3

Build IngestionAgent using BaseAgent \+ PDF \+ Supabase tools

agents/ingestion\.py working

5–6

C12, C13

Build orchestrator state machine \+ HITL approval queue logic

orchestrator/engine\.py \+ hitl\.py

6–7

C14, C23

Build scheduler \+ write agent tests with mocked Claude

scheduler\.py \+ tests

### Team D — Days 1–7

__Day__

__Agents__

__Task__

__Deliverable__

1

D1, D2, D13

FastAPI scaffold, config, CORS, lifespan events

main\.py \+ config\.py running

1–2

D3, D4

Build all Pydantic models \+ enums \(shared contracts for all teams\)

models/ complete

2–3

D16, D23

requirements\.txt \+ \.env\.example

Dependency management done

3–4

D5, D11

Build /api/bids \+ /api/health routes

Endpoints return data from Supabase

4–5

D8

Build /api/bids/ingest \(PDF upload \+ trigger agent\)

Upload triggers IngestionAgent

5–6

D14, D15

Dockerfile \+ docker\-compose for local dev

Container builds and runs

6–7

D19, D21

API tests \+ conftest with mock data

pytest green for all endpoints

__Phase 1 Gate__

Docker container runs\. POST /api/bids/ingest with a PDF → IngestionAgent processes it → RFP appears in Supabase → GET /api/bids returns it\. Supabase schema complete with pgvector\. All teams merge to develop\.

## Phase 2: Intelligence \(Days 8–14\)

__Goal: __Award data loaded, pricing engine live, qualification with HITL working end\-to\-end\.

__Demo: __Ingest RFP → QualificationAgent scores it → approval\_queue has pending item → POST /api/approvals/\{id\}/approve → bid advances to Decomposition\.

### Team A — Days 8–14

__Day__

__Agents__

__Task__

__Deliverable__

8–10

A10, A11, A12, A13

Build complete pricing\_service: benchmarks, model, inflate, compare

pricing\_service\.py all functions

10–11

A14

Define pricing tool schemas \+ executors

pricing\_tools\.py complete

11–13

A15, A16, A17

Build scraper\_service: canadabuys, pspc, normalize

scraper\_service\.py complete

13–14

A22

Tests for pricing \+ scraper services

All Phase 2 tests pass

### Team B — Days 8–14

__Day__

__Agents__

__Task__

__Deliverable__

8–10

B11, B12, B13

Run full award ingestion: 5 years PSPC \+ CanadaBuys

10,000\+ awards in DB

10–11

B14

Generate embeddings for all awards

All awards embedded \+ HNSW indexed

11–12

B15, B16

Build buyer profiles \+ vendor intelligence

Tables populated

12–13

B17

Calculate \+ materialize price benchmarks

price\_benchmarks view live

13–14

B18, B19

Expand templates to 25\+, seed past performance

Templates \+ past perf embedded

### Team C — Days 8–14

__Day__

__Agents__

__Task__

__Deliverable__

8–9

C4

Build AwardIntelAgent

agents/award\_intel\.py working

9–11

C5

Build QualificationAgent with HITL gate

agents/qualification\.py \+ HITL flow

11–12

C7

Build PricingAgent calling pricing tools

agents/pricing\.py working

12–13

C12

Extend orchestrator: discovered → qualified → decomposition routing

State machine handles first 3 stages

13–14

C23, C24

Agent tests \+ orchestrator tests

All Phase 2 tests pass

### Team D — Days 8–14

__Day__

__Agents__

__Task__

__Deliverable__

8–9

D6

Build /api/approvals routes: list, approve, reject

Approval endpoints working

9–10

D9, D10

Build /api/activity \+ /api/analytics routes

Activity \+ analytics data flowing

10–12

D12

Build auth middleware \+ rate limiting

API secured

12–14

D19, D20

API tests \+ first E2E test \(ingest → qualify → approve\)

E2E passes end\-to\-end

__Phase 2 Gate__

10,000\+ awards loaded\. Pricing engine returns benchmarks\. Full qualification flow: ingest → qualify → HITL approve → advance\. E2E test passes\. All teams merge\.

## Phase 3: Proposal Engine \(Days 15–21\)

__Goal: __Full pipeline: decompose → architect → draft → validate → assemble \.docx\.

__Demo: __Real CanadaBuys RFP processed end\-to\-end\. Assembled Word document downloaded\.

### Team A — Days 15–21

__Day__

__Agents__

__Task__

__Deliverable__

15–17

A18, A19

Build assembly\_service: proposal \.docx \+ compliance matrix

assembly\_service\.py complete

17–18

A20

Assembly tool schemas \+ executors

assembly\_tools\.py complete

18–20

A8

Optimize embed\_service\.similarity\_search: caching, ranking

Search < 150ms

20–21

A22

Integration tests for full service chain

All services tested together

### Team B — Days 15–21

__Day__

__Agents__

__Task__

__Deliverable__

15–16

B18

Expand templates to 40\+ with domain\-specific content

40 templates embedded

16–18

B6

Optimize materialized views, dept\-specific pricing

Queries < 100ms

18–20

B20

Full data integrity audit

Zero quality issues

20–21

B21

Migration docs, rollback test

Documentation complete

### Team C — Days 15–21

__Day__

__Agents__

__Task__

__Deliverable__

15–16

C6

Build DecomposerAgent

agents/decomposer\.py working

16–17

C8

Build ArchitectureAgent

agents/architecture\.py working

17–19

C9

Build WriterAgent with semantic retrieval loop

agents/writer\.py working

19–20

C10

Build ComplianceAgent with HITL gate

agents/compliance\.py working

20

C12

Complete orchestrator: all 7 stages routed

Full state machine working

21

C11

Build CopilotAgent for chat interface

agents/copilot\.py working

### Team D — Days 15–21

__Day__

__Agents__

__Task__

__Deliverable__

15–16

D7

Build /api/copilot/chat endpoint \(calls CopilotAgent\)

Copilot chat working

16–18

D5

Extend /api/bids with document download \(assembled \.docx\)

Download endpoint working

18–20

D20

Full E2E test: ingest → qualify → decompose → draft → comply → assemble

Complete pipeline E2E passes

20–21

D17, D18

CI/CD: GitHub Actions lint \+ test \+ build \+ deploy

Pipeline green

__Phase 3 Gate__

Real RFP processed end\-to\-end\. Assembled \.docx downloads\. Writer Agent uses semantic retrieval\. Compliance Agent catches gaps\. Copilot chat responds\. CI/CD deployed\.

## Phase 4: Polish & Launch \(Days 22–28\)

__Goal: __Production hardening, comprehensive testing, first real bid, investor demo ready\.

__Day__

__Team__

__Task__

__Deliverable__

22–23

A

Optimize all services: caching, connection pooling, error handling

All operations < 500ms p95

22–23

B

Pricing benchmark accuracy validation against known awards

Predictions within 15%

22–23

C

Prompt optimization: test variants, improve output quality

Better proposal drafts

22–23

D

Security audit: input validation, rate limits, injection prevention

Audit passed

23–25

A

Harden scrapers: rate limiting, proxy rotation, error recovery

Scrapers run 48h unattended

23–25

B

Re\-embed all templates with optimized model, tune HNSW params

Retrieval relevance improved

23–25

C

Error handling polish: retry, graceful degradation, agent timeouts

No silent failures

23–25

D

Load testing, monitoring, structured logging, error tracking

Monitoring live

25–27

ALL

Full regression: 3 different RFPs through complete pipeline

3 proposals generated

27–28

ALL

Documentation, README, deployment guide, first real bid

System operational, bid submitted

__Phase 4 Gate — LAUNCH__

First real CanadaBuys bid submitted\. Container deployed on Railway/Render\. CI/CD green\. Monitoring active\. Documentation complete\. Investor demo ready\.

# 5\. Cross\-Team Dependencies

__Dependency__

__From__

__To__

__When__

__Blocking?__

Pydantic models \(shared contracts\)

Team D

All teams

Phase 1 Day 1–2

YES — everyone imports models/

Supabase schema live

Team B

A, C, D

Phase 1 Day 1–3

YES — all queries need tables

pgvector \+ HNSW indexes

Team B

Team A

Phase 1 Day 2–3

YES — embed\_service needs pgvector

PDF tools complete

Team A

Team C

Phase 1 Day 3–4

YES — IngestionAgent needs pdf\_tools

Supabase tools complete

Team A

Team C

Phase 1 Day 5–6

YES — all agents need supabase\_tools

BaseAgent class complete

Team C

Team C \(all agents\)

Phase 1 Day 1–2

YES — all agents inherit from it

IngestionAgent working

Team C

Team D

Phase 1 Day 4–5

YES — /api/bids/ingest needs it

Award data loaded

Team B

A, C

Phase 2 Day 8–10

YES — pricing \+ intel need data

Pricing tools complete

Team A

Team C

Phase 2 Day 10–11

YES — PricingAgent needs them

QualificationAgent \+ HITL

Team C

Team D

Phase 2 Day 9–11

YES — approval API needs it

Embed search optimized

Team A

Team C

Phase 3 Day 18–20

YES — WriterAgent retrieval

Assembly tools complete

Team A

Team C

Phase 3 Day 17–18

YES — final pipeline step

CopilotAgent complete

Team C

Team D

Phase 3 Day 21

YES — chat endpoint needs it

# 6\. Risk Mitigation

__Risk__

__Impact__

__Mitigation__

Pydantic models delayed

Blocks ALL teams

Team D delivers models/ on Day 1\. Highest priority\.

Claude API rate limits

Slows agent processing

Exponential backoff in BaseAgent\. Batch where possible\.

Large RFP exceeds context

Writer Agent fails

pdf\_service\.chunk\_document splits before Claude sees it\. Never pass raw 200\-page docs\.

pgvector search slow

Retrieval bottleneck

HNSW tuning \(m=16, ef=64\)\. Caching frequent queries\.

Container deployment issues

Can’t demo

Docker tested locally first\. Railway/Render have instant rollback\.

Agent output quality

Proposals aren’t competitive

Phase 4 dedicated to prompt optimization\. A/B test prompt variants\.

Scraping blocked

No new opportunities

User\-agent rotation, rate limiting\. Manual PDF upload as fallback\.

Team merge conflicts

Integration fails

Strict directory ownership\. Pydantic models are the contract boundary\.

# Appendix: Quick Reference

__Metric__

__Value__

Total Teams

4 parallel Claude Code sessions

Total Sub\-Agents

92 \(22 \+ 22 \+ 24 \+ 24\)

Architecture

Pure Python — no n8n, no VPS, no GUI tools

Core Agents

8 Python classes \+ 1 Copilot \+ 1 Orchestrator

Services

5 \(PDF, Embedding, Pricing, Scraper, Assembly\)

API Endpoints

11 FastAPI routes

Database Tables

15\+ across 3 groups with pgvector

HITL Checkpoints

3 \(Qualification, Compliance, Submission\)

Frontend

v0\-generated React on Vercel \(separate from this plan\)

Deployment

Docker container → Railway / Render / Fly\.io

Lock\-in

ZERO — portable to any Docker host

Timeline

28 days \(4 phases\)

