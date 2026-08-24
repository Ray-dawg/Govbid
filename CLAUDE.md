# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

GovBid AI is a government bid management platform for Canadian federal procurement. It features a Kanban pipeline, analytics, document management, an AI copilot chat panel with bid-focus and strategy evaluation, and bid detail modals.

The planned full stack is FastAPI + Anthropic SDK + Supabase + 8 AI agents (see README.md for backend architecture), but the **frontend is currently a standalone prototype with static mock data** — no backend, API routes, or database are wired up yet.

## Repository Structure

- `frontend/` — Next.js 16 dashboard (all current development happens here)
- `govbid/` — FastAPI backend (planned, see README.md for API endpoints)
- `govbid-prd-v2.docx` — Product requirements document
- `govbid-devplan-v2.docx` — Development plan

## Commands

All commands run from the `frontend/` directory:

```bash
cd frontend
npm run dev      # Start dev server (Next.js 16, Turbopack)
npm run build    # Production build (TypeScript errors ignored via next.config.mjs)
npm run start    # Serve production build
npm run lint     # ESLint
```

No test runner is configured.

## Architecture

**Single-page client app** — The entire app renders from `app/page.tsx` as a `"use client"` component. Navigation between pages (overview, pipeline, analytics, documents, contracts, activity, settings) is handled via React state (`currentPage`), not file-system routing. There is only one route (`/`).

**AppContext** (`app/page.tsx`) — Central state provider accessed via `useApp()` hook. Contains:
- `theme` / `setTheme` — light/dark mode
- `bids` / `setBids` — the full bids array (initialized from mock data)
- `selectedBid` / `setSelectedBid` — opens the bid detail modal
- `aiStrategy` / `setAIStrategy` — AI strategy preferences (tags, departments, keywords, value range)
- `copilotBid` / `setCopilotBid` — the bid currently focused in the copilot panel
- `notifications` / `setNotifications` — notification toggle settings
- `aiConfig` / `setAiConfig` — AI behavior toggles (human-in-loop, auto-qualification, auto-submit)

**Data layer** — `lib/data.ts` exports typed mock data (`bidsData`: 9 sample bids) and helper functions (`formatCurrency`, `getBidsByStage`, `getCriticalBids`, etc.). All domain types are defined here.

**Key domain types:**
- `Stage`: "discovered" | "qualified" | "decomposition" | "drafting" | "review" | "ready" | "submitted"
- `Priority`: "CRITICAL" | "HIGH" | "MEDIUM" | "LOW"
- `Bid`: Core entity with solicitation, title, buyer, department, value, stage, score, priority, agent, tags, documents, activity
- `AIStrategy`: Focus tags, departments, keywords, value range — used by copilot for bid evaluation

**AI Copilot** (`components/copilot-panel.tsx`) — Slide-out panel with:
- Bid focus selector dropdown (filters responses to a specific bid/RFP)
- Strategy-aware responses (evaluates bids against `aiStrategy` from settings)
- Keyword-based response generation (no real AI backend yet — `generateResponse()` does string matching)
- Quick actions: Compliance Audit, Draft Section, Win Analysis, Deadlines, Strategy Check

**AI Strategy** (configured in settings, consumed by copilot) — Soft preferences, not hard filters. Bids are scored against strategy criteria; non-matching bids remain visible but the copilot recommends against investing resources in them.

## UI & Styling

- **shadcn/ui** (new-york style) + **Radix UI** primitives — 50+ components in `components/ui/`
- **Tailwind CSS v4** with `@tailwindcss/postcss` — configured in `postcss.config.mjs`
- **Custom "Precision Monochrome" design system** — `globals.css` defines an ink scale (ink00–ink100) using OKLch values, with semantic colors (accent, ok, warn) for both light/dark modes
- **Fonts**: Outfit (sans) and IBM Plex Mono (mono) loaded via `next/font/google` in `app/layout.tsx`
- **Dark mode forced** by default (`<html className="dark">`)
- Class composition uses `cn()` from `lib/utils.ts` (clsx + tailwind-merge)
- Custom icons in `components/icons.tsx` — SVG components with `size` and `className` props

## Component Organization

- `components/pages/` — Full page views (overview, pipeline, analytics, documents, contracts, activity, settings)
- `components/ui/` — shadcn/ui primitives (do not hand-edit without reason)
- `components/` root — App-specific: sidebar, top-bar, copilot-panel, bid-card, bid-detail-modal, icons
- `hooks/` — use-toast, use-mobile

## Path Aliases

`@/*` maps to the `frontend/` root (configured in `tsconfig.json`). Import as `@/components/...`, `@/lib/...`, `@/hooks/...`.

## Build Notes

- `next.config.mjs` sets `typescript.ignoreBuildErrors: true` and `images.unoptimized: true`
- No API routes, no server actions, no database — purely client-side rendering
- Vercel Analytics is integrated (`@vercel/analytics`)
- The app uses React 19 and Next.js 16 with Turbopack as the default bundler
