__GovBid AI__

CanadaBuys AI Operating System

__Product Requirements Document__

&

__System Architecture Plan__

Version 3\.0 — Pure Python Architecture

__No n8n  ·  No VPS Lock\-in  ·  No GUI Tools__

February 2026  |  CONFIDENTIAL

__Product__

GovBid AI — CanadaBuys OS

__Author__

Patrice D\., Founder & CEO

__Company__

Myra AI Inc\.

__Backend__

Python \+ FastAPI \+ Anthropic SDK

__Data__

Supabase \(Postgres \+ pgvector\)

__Frontend__

React \(v0/Vercel\)

__Agents__

8 Python Agent Classes

__Deployment__

Container\-based \(Railway/Render/Fly\.io\)

__Lock\-in__

ZERO — runs anywhere Docker runs

# 1\. Product Vision

## 1\.1 The Problem

Canadian government procurement is a $200B\+ annual market\. Responding to RFPs on CanadaBuys requires 40–120 hours of manual work per bid\. Most firms pursue 2–3 bids per quarter\. Non\-incumbent win rates hover around 15–20%\.

## 1\.2 The Solution

GovBid AI is an agent\-based AI system that automates the entire CanadaBuys bid response lifecycle: ingest opportunities, qualify them, decompose requirements, draft proposals, validate compliance, and assemble submission\-ready documents — all with human\-in\-the\-loop control\.

__Demo Moment__

Drop an RFP PDF → the system qualifies it in seconds → decomposes requirements → drafts every section with semantic retrieval from past wins → validates compliance → assembles a Word document\. The entire pipeline runs as Python code\. No GUI tools, no manual orchestration, no vendor lock\-in\.

## 1\.3 Target Metrics

__Metric__

__Manual__

__GovBid AI__

Time from RFP to draft

40–120 hours

< 24 hours

Bids per quarter

2–3

10–15

Mandatory compliance errors

5–10%

0% \(agent\-validated\)

Pricing accuracy

Best guess

±15% of benchmark median

Knowledge reuse

Copy\-paste

Semantic retrieval, compounding

# 2\. Architecture — Pure Python, Zero Lock\-in

The previous architecture relied on n8n for orchestration and a self\-hosted VPS\. This version eliminates both\. Every component is Python code that runs in any Docker container\. The orchestration layer, agent logic, and tool services are all in the same Python monorepo\.

__Key Principle__

If it can’t be built, tested, and deployed by Claude Code in a terminal, it doesn’t belong in this architecture\. No GUI\-first tools\. No config\-file orchestrators\. Pure code\.

## 2\.1 Technology Stack

__Layer__

__Technology__

__Responsibility__

__Why__

Agent Engine

Python \+ Anthropic SDK

8 agent classes with tool use, state machine orchestrator, HITL gates

Pure code, testable with pytest, no framework overhead

API Layer

FastAPI

REST endpoints for frontend, webhook receivers, Copilot chat API

Async, fast, auto\-docs, Pydantic validation

Compute Services

Python modules

PDF processing, embedding pipeline, pricing engine, document assembly

Same codebase as agents — direct function calls, no HTTP overhead

Data Layer

Supabase \(Postgres \+ pgvector\)

Structured data, vector embeddings, RLS, real\-time subscriptions, auth

Managed Postgres, built\-in pgvector, real\-time for frontend

Frontend

React \+ Vercel \(v0\-generated\)

Kanban UI, bid details, AI Copilot, approval workflows

v0 generates the frontend; connects to FastAPI \+ Supabase

Scheduling

APScheduler \(in\-process\)

Cron jobs for CanadaBuys polling, award data refresh, benchmark recalc

No external scheduler needed — runs inside the Python process

Deployment

Docker → Railway / Render / Fly\.io

Container\-based, deploy anywhere, horizontal scaling

Zero VPS management, zero lock\-in, scale on demand

## 2\.2 What We Eliminated

__Removed__

__Replaced By__

__Why__

n8n

Python orchestrator \+ agent classes

n8n workflows are GUI\-built JSON blobs — Claude Code can’t build them effectively\. Python is testable, versionable, debuggable\.

Self\-hosted VPS

Container deployment \(Railway/Render/Fly\)

No server management, no SSH, no Nginx config, no SSL certs\. Push code, it deploys\.

LangChain

Anthropic SDK directly

LangChain adds abstraction over Claude’s native tool use\. Direct SDK is simpler, faster, fewer dependencies\.

n8n Wait for Approval

Supabase approval\_queue polling

Agent checks approval\_queue table, pauses execution until human approves in the UI\. Same result, pure code\.

n8n Cron triggers

APScheduler

In\-process Python scheduler\. One line to set up\. No external service\.

n8n Sub\-workflows

Python function calls

Agents call other agents directly as Python functions\. Zero network overhead\.

## 2\.3 Deployment

__Service__

__Platform__

__URL Pattern__

__Config__

Python Backend \(FastAPI \+ Agents\)

Railway / Render / Fly\.io

api\.govbid\.ai

Dockerfile, env vars, auto\-deploy from Git

Supabase

Supabase Cloud \(Canada\)

db\.govbid\.supabase\.co

Managed, Canadian region

Frontend

Vercel

app\.govbid\.ai

v0\-generated React app, auto\-deploy from Git

__Zero Lock\-in__

The entire backend is a single Docker container running FastAPI\. It deploys identically on Railway, Render, Fly\.io, AWS ECS, GCP Cloud Run, Azure Container Apps, or a $5 VPS\. Move anytime by pointing DNS and setting env vars\.

# 3\. Codebase Structure

One Python monorepo\. Every component is importable, testable, and deployable together\.

govbid/
├── main\.py                    \# FastAPI app entry point
├── config\.py                  \# Env vars, Supabase client, Anthropic client
├── orchestrator/
│   ├── engine\.py              \# State machine: routes bids through 7 stages
│   ├── scheduler\.py           \# APScheduler cron jobs
│   └── hitl\.py                \# Human\-in\-the\-loop: approval queue polling
├── agents/
│   ├── base\.py                \# BaseAgent class with Claude tool\-use pattern
│   ├── ingestion\.py           \# Opportunity Ingestion Agent
│   ├── award\_intel\.py         \# Historical Award Intelligence Agent
│   ├── qualification\.py       \# Bid Qualification Agent \(Go/No\-Go\)
│   ├── decomposer\.py          \# Requirements Decomposer Agent
│   ├── pricing\.py             \# Pricing Guidance Agent
│   ├── architecture\.py        \# Proposal Architecture Agent
│   ├── writer\.py              \# Proposal Writer Agent
│   └── compliance\.py          \# Compliance & Risk Agent
├── tools/
│   ├── supabase\_tools\.py      \# All Supabase query/insert/update tools
│   ├── pdf\_tools\.py           \# PDF extract, tables, chunk
│   ├── embed\_tools\.py         \# Embedding generation \+ pgvector search
│   ├── pricing\_tools\.py       \# Financial calculations, benchmarks, CPI
│   └── assembly\_tools\.py      \# Word doc \+ Excel matrix generation
├── prompts/
│   ├── ingestion\.md           \# System prompt for each agent
│   ├── qualification\.md
│   ├── decomposer\.md
│   ├── pricing\.md
│   ├── architecture\.md
│   ├── writer\.md
│   ├── compliance\.md
│   └── copilot\.md
├── api/
│   ├── routes\_bids\.py         \# CRUD \+ state transitions for bids
│   ├── routes\_approvals\.py    \# Approval endpoints \(approve/reject\)
│   ├── routes\_copilot\.py      \# AI Copilot chat endpoint
│   ├── routes\_ingest\.py       \# Manual RFP upload \+ trigger ingestion
│   └── routes\_health\.py       \# Health, metrics, status
├── services/
│   ├── pdf\_service\.py         \# pymupdf \+ pdfplumber extraction
│   ├── embed\_service\.py       \# Anthropic/OpenAI embeddings \+ pgvector
│   ├── pricing\_service\.py     \# Percentile math, CPI, margin analysis
│   ├── scraper\_service\.py     \# CanadaBuys \+ PSPC scraping
│   └── assembly\_service\.py    \# python\-docx \+ openpyxl document generation
├── models/
│   ├── schemas\.py             \# Pydantic models for all data types
│   └── enums\.py               \# PipelineStage, Priority, RequirementType enums
├── tests/
│   ├── test\_agents\.py         \# Agent unit tests with mocked Claude
│   ├── test\_services\.py       \# Service unit tests
│   ├── test\_orchestrator\.py   \# State machine tests
│   ├── test\_api\.py            \# FastAPI endpoint tests
│   └── conftest\.py            \# Fixtures, mock data
├── supabase/
│   ├── migrations/            \# SQL migration files
│   └── seed/                  \# Seed data scripts
├── Dockerfile
├── docker\-compose\.yml
├── requirements\.txt
└── \.github/workflows/     \# CI/CD

# 4\. Orchestrator Engine

The orchestrator is a Python state machine that replaces n8n entirely\. It manages bid progression through 7 stages, routes work to the correct agent, handles HITL checkpoints, and logs every action\.

## 4\.1 State Machine

Each bid has a current\_stage\. The orchestrator defines valid transitions and the conditions required for each\.

__From__

__To__

__Trigger__

__Agent__

__HITL Gate__

\(new\)

Discovered

Ingestion completes

IngestionAgent\.run\(\)

No

Discovered

Qualified

Ingestion done

QualificationAgent\.run\(\)

YES — human must approve Go

Qualified

Decomposition

Human approves Go

DecomposerAgent\.run\(\)

No

Decomposition

Drafting

Decomposition done

PricingAgent \+ ArchitectureAgent \+ WriterAgent

No \(parallel\)

Drafting

Review

All sections drafted

ComplianceAgent\.run\(\)

YES — human resolves flags

Review

Ready to Submit

Compliance passes

None

YES — final sign\-off

Ready to Submit

Submitted

Human approves submit

None

No

## 4\.2 HITL Implementation

No n8n Wait for Approval node\. Instead:

- Agent writes a row to the approval\_queue table in Supabase with checkpoint\_type, bid\_id, and status: 'pending'
- Agent function returns and the orchestrator marks the bid as 'awaiting\_approval'
- The frontend shows the approval UI — human clicks Approve or Reject
- Frontend POSTs to /api/approvals/\{id\}/approve — FastAPI updates approval\_queue status
- A background task \(APScheduler, every 5 seconds\) checks for newly approved items and resumes the orchestrator for that bid

The result is identical to n8n’s Wait for Approval but implemented in pure Python with zero external dependencies\.

## 4\.3 Scheduling

\# In scheduler\.py
from apscheduler\.schedulers\.asyncio import AsyncIOScheduler

scheduler = AsyncIOScheduler\(\)
scheduler\.add\_job\(ingest\_new\_opportunities, 'interval', hours=6\)
scheduler\.add\_job\(refresh\_award\_data, 'cron', day\_of\_week='mon', hour=2\)
scheduler\.add\_job\(refresh\_benchmarks, 'cron', day\_of\_week='mon', hour=4\)
scheduler\.add\_job\(check\_approvals, 'interval', seconds=5\)
scheduler\.start\(\)

# 5\. Agent Specifications

Each agent is a Python class inheriting from BaseAgent\. BaseAgent provides the Claude API call pattern with tool use, structured output, logging, and error handling\.

## 5\.1 BaseAgent Pattern

class BaseAgent:
    def \_\_init\_\_\(self, name: str, system\_prompt: str, tools: list\[dict\]\):
        self\.client = anthropic\.Anthropic\(\)
        self\.name = name
        self\.prompt = system\_prompt
        self\.tools = tools

    async def run\(self, rfp\_id: str, context: dict\) \-> AgentResult:
        \# 1\. Load prompt from prompts/\{name\}\.md
        \# 2\. Call claude with tools until done
        \# 3\. Execute tool calls against services/supabase
        \# 4\. Log to agent\_logs table
        \# 5\. Return structured AgentResult
        messages = \[\{'role': 'user', 'content': self\.build\_input\(rfp\_id, context\)\}\]
        while True:
            response = self\.client\.messages\.create\(
                model='claude\-sonnet\-4\-20250514',
                max\_tokens=4096,
                system=self\.prompt,
                tools=self\.tools,
                messages=messages
            \)
            \# Handle tool\_use blocks, execute tools, append results
            \# Break when response has no more tool\_use
            if response\.stop\_reason == 'end\_turn':
                break
        return self\.parse\_result\(response\)

## 5\.2 Agent Roster

__Agent__

__Class__

__Tools__

__Output__

Ingestion

IngestionAgent

scrape\_canadabuys, pdf\_extract, pdf\_chunk, supabase\_insert\_rfp, generate\_embedding

Normalized RFP object in Supabase with embedding

Award Intelligence

AwardIntelAgent

query\_awards, semantic\_search\_awards, get\_vendor\_history, get\_buyer\_profile, compute\_benchmarks

Intelligence package: benchmarks, incumbent, buyer profile, similar awards

Qualification

QualificationAgent

get\_rfp, check\_eligibility, get\_historical\_wins, get\_capacity, get\_intelligence

Go/No\-Go decision with score, rationale, risk flags → HITL gate

Decomposer

DecomposerAgent

get\_rfp\_chunks, extract\_tables, write\_requirement, write\_checklist, search\_similar\_requirements

Structured requirement objects \+ compliance checklist

Pricing

PricingAgent

query\_award\_history, semantic\_search\_awards, get\_benchmarks, calculate\_model, adjust\_inflation

Pricing model with ranges, labour rates, risk assessment

Architecture

ArchitectureAgent

get\_requirements, get\_rfp\_metadata, write\_architecture

Proposal outline with page budgets and section instructions

Writer

WriterAgent

get\_section\_instructions, search\_similar\_sections, get\_boilerplate, get\_past\_performance, write\_section

Draft proposal sections with requirement traceability

Compliance

ComplianceAgent

get\_all\_sections, get\_all\_requirements, validate\_mandatory, check\_formatting, generate\_matrix

Compliance result → pass or flag for HITL review

Each agent’s tools are Python functions in the /tools directory that directly call services or Supabase\. No HTTP overhead between agents and tools — they’re in the same process\.

## 5\.3 Tool Implementation Pattern

Tools are defined as Anthropic tool\-use compatible JSON schemas and implemented as Python functions:

\# tools/supabase\_tools\.py

TOOL\_QUERY\_AWARDS = \{
    'name': 'query\_awards',
    'description': 'Query historical contract awards by department, NAICS, value range',
    'input\_schema': \{
        'type': 'object',
        'properties': \{
            'department': \{'type': 'string'\},
            'naics': \{'type': 'string'\},
            'min\_value': \{'type': 'number'\},
            'max\_value': \{'type': 'number'\},
        \},
        'required': \['department'\]
    \}
\}

async def execute\_query\_awards\(params: dict\) \-> dict:
    query = supabase\.table\('awards'\)\.select\('\*'\)
    if params\.get\('department'\):
        query = query\.eq\('buyer\_dept', params\['department'\]\)
    \# \.\.\. build query from params
    result = query\.execute\(\)
    return \{'awards': result\.data, 'count': len\(result\.data\)\}

# 6\. Compute Services

These are Python modules imported directly by agent tools\. No HTTP calls between services — everything runs in the same process\.

## 6\.1 PDF Service

__Function__

__Input__

__Output__

__Library__

extract\_text\(pdf\_bytes\)

PDF binary

Structured chunks: text, page, section headers

pymupdf \(fitz\)

extract\_tables\(pdf\_bytes\)

PDF binary

JSON arrays of tabular data

pdfplumber, tabula\-py

chunk\_document\(text, config\)

Full text \+ chunk config

Sections sized for Claude context window

Custom splitter

## 6\.2 Embedding Service

__Function__

__Input__

__Output__

__Library__

generate\_embedding\(text\)

Text string

Vector \(1536d\)

anthropic SDK \(voyage\-3\) or openai SDK

batch\_embed\(texts\)

Text array

Vector array

Same \+ asyncio batching

similarity\_search\(query, table, k\)

Query text \+ target table

Top\-k matches with scores

supabase\-py \+ pgvector

## 6\.3 Pricing Service

__Function__

__Input__

__Output__

__Library__

compute\_benchmarks\(naics, dept\)

NAICS \+ department

Percentile distributions \(p25, median, p75\)

pandas, scipy\.stats

build\_pricing\_model\(categories, rates\)

Labour categories \+ proposed rates

Total cost, margin, underbid/overbid risk

numpy, pandas

adjust\_inflation\(rates, years\)

Base rates \+ contract years

CPI\-adjusted rates

Bank of Canada CPI data

compare\_pricing\(proposed, benchmarks\)

Proposed vs benchmark

Positioning analysis \+ risk score

scipy\.stats

## 6\.4 Scraper Service

__Function__

__Input__

__Output__

__Library__

scrape\_canadabuys\(filters\)

NAICS, dept, date filters

Raw opportunity listings

aiohttp, beautifulsoup4

scrape\_pspc\_awards\(date\_range\)

Date range

Raw award records

aiohttp, beautifulsoup4

normalize\_award\(raw\)

Raw scraped record

Canonical award object matching schema

Custom normalizer

## 6\.5 Assembly Service

__Function__

__Input__

__Output__

__Library__

assemble\_proposal\(rfp\_id\)

RFP ID

Formatted Word \.docx with TOC, headers, sections

python\-docx, jinja2

generate\_compliance\_matrix\(rfp\_id\)

RFP ID

Excel cross\-reference matrix

openpyxl

# 7\. FastAPI Endpoints

The API layer connects the frontend to the backend\. The frontend \(v0\-generated React on Vercel\) calls these endpoints\.

__Endpoint__

__Method__

__Purpose__

__Called By__

/api/bids

GET

List all bids with filters \(stage, dept, priority\)

Frontend Kanban

/api/bids/\{id\}

GET

Full bid detail with requirements, sections, pricing

Frontend Detail Modal

/api/bids/\{id\}/advance

POST

Manually advance bid to next stage

Frontend \(drag\-and\-drop\)

/api/bids/ingest

POST

Upload RFP PDF, trigger ingestion agent

Frontend Upload

/api/approvals

GET

List pending approvals

Frontend Approval UI

/api/approvals/\{id\}/approve

POST

Approve a HITL checkpoint

Frontend Approve Button

/api/approvals/\{id\}/reject

POST

Reject a HITL checkpoint

Frontend Reject Button

/api/copilot/chat

POST

Send message to AI Copilot, get response

Frontend Copilot Panel

/api/activity

GET

Get agent \+ human activity log

Frontend Activity Page

/api/analytics

GET

Aggregated pipeline analytics

Frontend Analytics Page

/api/health

GET

Service health \+ version

Monitoring

# 8\. Supabase Database Schema

Identical to v2 — 15\+ tables across 3 groups with pgvector and RLS\. See the full table specs in the companion dev plan\.

## 8\.1 Core Tables

rfps, requirements, proposal\_sections, pricing\_models, compliance\_checklists, bid\_state

## 8\.2 Award Intelligence Tables

awards, award\_line\_items, buyer\_profiles, price\_benchmarks \(materialized view\), vendor\_intelligence

## 8\.3 System Tables

agent\_logs, approval\_queue, templates, company\_profile

__pgvector__

HNSW indexes on rfps\.embedding, awards\.embedding, templates\.embedding\. Cosine distance operator \(<=>\)\. Dimension: 1536\.

# 9\. Frontend Architecture

The frontend is generated by Vercel v0 from a comprehensive design spec and deployed on Vercel\. It connects to the backend via two channels:

- FastAPI REST endpoints \(api\.govbid\.ai\) for actions: approvals, copilot chat, bid operations
- Supabase JS client \(direct\) for data reads and real\-time subscriptions on bid\_state changes

The frontend is NOT built by the Claude Code teams\. It is generated by v0 from a standalone design prompt, then wired to the API layer\. The Claude Code teams focus exclusively on the Python backend\.

__Page__

__Data Source__

__Real\-time?__

Overview

Supabase \(aggregated queries\)

Yes — metrics update on bid\_state changes

Pipeline \(Kanban\)

Supabase \(rfps \+ bid\_state\)

Yes — cards move on state transitions

Analytics

FastAPI /api/analytics

No — refreshes on page load

Documents

Supabase \(proposal\_sections\)

Yes — updates as Writer Agent completes sections

Contracts

Supabase \(rfps where status in submitted, ready\)

Yes

Activity Log

Supabase \(agent\_logs\)

Yes — new entries appear in real\-time

Settings

Local state \+ Supabase \(user preferences\)

No

# 10\. Security & Compliance

__Concern__

__Mitigation__

Data residency

Supabase in Canadian region\. Container deployed in Canadian datacenter \(Railway Montreal / Render\)\.

Auth

Supabase Auth for frontend\. API key authentication for backend endpoints\. CORS restricted to frontend domain\.

Audit trail

Every agent action logged to agent\_logs with input/output summaries, tokens, cost, duration\.

AI output control

All proposals require human HITL approval\. Three gates: Qualification, Compliance, Final Submission\.

Secrets

Environment variables in container runtime\. Never in code\. \.env\.example documents required vars\.

API security

FastAPI with Pydantic validation on all inputs\. Rate limiting via slowapi\. No public endpoints without auth\.

# Appendix: Environment Variables

SUPABASE\_URL=https://xxx\.supabase\.co
SUPABASE\_ANON\_KEY=eyJ\.\.\.
SUPABASE\_SERVICE\_KEY=eyJ\.\.\.
ANTHROPIC\_API\_KEY=sk\-ant\-\.\.\.
EMBEDDING\_MODEL=voyage\-3
CANADABUYS\_BASE\_URL=https://canadabuys\.canada\.ca
CORS\_ORIGINS=https://app\.govbid\.ai
LOG\_LEVEL=INFO
SCHEDULER\_ENABLED=true

