"use client"

import { DocumentsTab } from "@/components/bid/documents-tab"
import { DraftTab } from "@/components/bid/draft-tab"
import { RequirementsTab } from "@/components/bid/requirements-tab"
import { useOnBidChanged } from "@/components/bid/shared-bid"
import { SubmissionTab } from "@/components/bid/submission-tab"
import { SummaryTab } from "@/components/bid/summary-tab"
import { TrackingTab } from "@/components/bid/tracking-tab"
import { ClosingPill } from "@/components/opportunity-bits"
import { EmptyState, ErrorNote, Loading, Note, Panel, Pill } from "@/components/kit"
import { api } from "@/lib/api"
import { money, STAGE_LABEL } from "@/lib/format"
import { bidHref, hrefFor } from "@/lib/router"
import { useQuery } from "@/lib/use-api"
import { cn } from "@/lib/utils"
import { STAGES, type Bid, type Requirement, type Section } from "@/lib/types"
import { useRole, VIEWER_REASON } from "@/lib/session"

interface BidDetail {
  bid: Bid
  requirements: Requirement[]
  sections: Section[]
}

const TABS = [
  ["summary", "Summary"],
  ["requirements", "Requirements"],
  ["draft", "Draft"],
  ["documents", "Documents"],
  ["submission", "Submission"],
  ["tracking", "Tracking"],
] as const

type TabId = (typeof TABS)[number][0]

function tabFromSegment(seg: string | undefined): TabId | null {
  if (!seg) return "summary"
  return TABS.some(([id]) => id === seg) ? (seg as TabId) : null
}

export function BidPage({ bidId, tab }: { bidId?: string; tab?: string }) {
  if (!bidId) {
    return (
      <div className="mx-auto max-w-3xl">
        <Panel>
          <EmptyState title="No bid chosen">
            Pick a tender from the <a className="text-accent hover:underline" href={hrefFor("pipeline")}>pipeline</a> or from{" "}
            <a className="text-accent hover:underline" href={hrefFor("opportunities")}>opportunities</a>.
          </EmptyState>
        </Panel>
      </div>
    )
  }
  return <LoadedBid bidId={bidId} tab={tab} />
}

function LoadedBid({ bidId, tab }: { bidId: string; tab?: string }) {
  const q = useQuery(() => api.get<BidDetail>(`/bids/${encodeURIComponent(bidId)}`), [bidId], { pollMs: 20_000 })
  useOnBidChanged(bidId, () => void q.reload())
  const { isViewer } = useRole()

  if (q.loading) return <Loading label="Loading the bid" />
  if (q.error && !q.data) {
    if (q.error.status === 404) {
      return (
        <div className="mx-auto max-w-3xl">
          <Panel>
            <EmptyState title="No such bid">
              There is no tender with this address. It may have been removed, or the link may be mistyped. Look for it in{" "}
              <a className="text-accent hover:underline" href={hrefFor("opportunities")}>opportunities</a>.
            </EmptyState>
          </Panel>
        </div>
      )
    }
    return (
      <div className="mx-auto max-w-3xl">
        <ErrorNote error={q.error} onRetry={() => void q.reload()} />
      </div>
    )
  }
  const detail = q.data!
  const bid = detail.bid
  const active = tabFromSegment(tab)

  return (
    <div className="mx-auto max-w-5xl space-y-4">
      <a href={hrefFor("pipeline")} className="inline-block text-xs text-ink60 hover:text-accent">
        ← Back to the pipeline
      </a>

      <header className="space-y-3">
        <div>
          <h1 className="text-lg font-semibold leading-snug text-ink95">{bid.title}</h1>
          <p className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[13px] text-ink60">
            <span className="font-mono">{bid.solicitation_number ?? "no solicitation number"}</span>
            <span aria-hidden>·</span>
            <span>{bid.department ?? "department not stated"}</span>
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <ClosingPill iso={bid.closing_date} />
          <Pill title="The estimated value stated by the tender, if it states one">Value {money(bid.estimated_value)}</Pill>
          {bid.rfp_status !== "active" && <Pill tone="warn">tender is {bid.rfp_status}</Pill>}
        </div>
        <StageStrip stage={bid.stage} />
      </header>

      {isViewer && <Note>{VIEWER_REASON} Buttons that change this bid are switched off for you.</Note>}
      {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} />}

      <nav aria-label="Bid sections" className="border-b border-ink15">
        <ul className="-mb-px flex flex-wrap gap-1">
          {TABS.map(([id, label]) => {
            const current = active === id
            const count = id === "requirements" ? detail.requirements.length : id === "draft" ? detail.sections.length : null
            return (
              <li key={id}>
                <a
                  href={bidHref(bidId, id === "summary" ? undefined : id)}
                  aria-current={current ? "page" : undefined}
                  className={cn(
                    "inline-flex items-center gap-1.5 border-b-2 px-3 py-2 text-[13px] outline-none focus-visible:ring-2 focus-visible:ring-accent/50",
                    current ? "border-accent font-medium text-ink95" : "border-transparent text-ink60 hover:text-ink90",
                  )}
                >
                  {label}
                  {count !== null && count > 0 && (
                    <span className="rounded-full bg-ink10 px-1.5 py-0.5 text-[10px] tabular-nums text-ink70">
                      {count}
                      <span className="sr-only"> {id === "requirements" ? "requirements" : "sections"}</span>
                    </span>
                  )}
                </a>
              </li>
            )
          })}
        </ul>
      </nav>

      <div>
        {active === null && (
          <Panel>
            <EmptyState title="No such section">
              This bid has no “{tab}” section. Choose one from the tabs above, or go to the{" "}
              <a className="text-accent hover:underline" href={bidHref(bidId)}>summary</a>.
            </EmptyState>
          </Panel>
        )}
        {active === "summary" && <SummaryTab bidId={bidId} />}
        {active === "requirements" && <RequirementsTab bidId={bidId} />}
        {active === "draft" && <DraftTab bidId={bidId} />}
        {active === "documents" && <DocumentsTab bidId={bidId} />}
        {active === "submission" && <SubmissionTab bidId={bidId} />}
        {active === "tracking" && <TrackingTab bidId={bidId} />}
      </div>
    </div>
  )
}

function StageStrip({ stage }: { stage: Bid["stage"] }) {
  const at = STAGES.indexOf(stage)
  return (
    <div>
      <p className="mb-1.5 text-[13px] text-ink80">
        Stage: <strong className="font-semibold text-ink95">{STAGE_LABEL[stage]}</strong>{" "}
        <span className="text-ink60">(step {at + 1} of {STAGES.length})</span>
      </p>
      <ol aria-label="Stages of a bid" className="flex flex-wrap gap-1">
        {STAGES.map((s, i) => {
          const state = i < at ? "done" : i === at ? "current" : "to come"
          return (
            <li
              key={s}
              aria-current={state === "current" ? "step" : undefined}
              className={cn(
                "flex items-center gap-1 rounded-md border px-2 py-1 text-[11px] leading-none",
                state === "current"
                  ? "border-accent/60 bg-accent/10 font-semibold text-accent"
                  : state === "done"
                    ? "border-ink15 bg-ink10 text-ink70"
                    : "border-ink15 border-dashed text-ink50",
              )}
            >
              <span className="tabular-nums">{i + 1}.</span>
              {STAGE_LABEL[s]}
              <span className="sr-only"> ({state})</span>
              {state === "current" && <span aria-hidden className="text-[10px] uppercase tracking-wide">now</span>}
              {state === "done" && <span aria-hidden>✓</span>}
            </li>
          )
        })}
      </ol>
    </div>
  )
}
