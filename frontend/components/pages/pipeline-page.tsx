"use client"

import { ClosingPill, SubmitPill, VerdictPill, WaitingPills } from "@/components/opportunity-bits"
import { ErrorNote, Loading, PageHeader } from "@/components/kit"
import { api } from "@/lib/api"
import { money, STAGE_LABEL } from "@/lib/format"
import { bidHref, hrefFor } from "@/lib/router"
import { useQuery } from "@/lib/use-api"
import { STAGES, type Opportunity, type OpportunityList, type Stage } from "@/lib/types"

const PER_COLUMN = 20

interface Column {
  stage: Stage
  items: Opportunity[]
  total: number
}

// Each column is its own question to the server, so a column's count is the real count, not the length of
// whatever happened to be loaded. Tenders move between columns only through the approval gates, so the cards
// are not draggable: dragging one would suggest a shortcut that does not exist.

export function PipelinePage() {
  const q = useQuery(
    async (): Promise<Column[]> => {
      const results = await Promise.all(
        STAGES.map((stage) => api.get<OpportunityList>("/opportunities", { stage, sort: "closing", limit: PER_COLUMN })),
      )
      return results.map((r, i) => ({ stage: STAGES[i], items: r.opportunities, total: r.total }))
    },
    [],
    { pollMs: 30_000 },
  )

  if (q.loading) return <Loading label="Loading the pipeline" />
  if (q.error && !q.data) return <ErrorNote error={q.error} onRetry={() => void q.reload()} />
  const columns = q.data!
  const open = columns.reduce((n, c) => n + c.total, 0)

  return (
    <div className="flex h-full min-h-0 flex-col">
      <PageHeader
        title="Pipeline"
        subtitle={`${open} open tender${open === 1 ? "" : "s"}. A tender moves right when a person approves a step; one opted in to automatic running still stops at each approval.`}
      />
      {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} className="mb-3" />}
      <div className="flex min-h-0 flex-1 gap-3 overflow-x-auto pb-2" role="list" aria-label="Pipeline stages">
        {columns.map((col) => (
          <section key={col.stage} role="listitem" aria-label={`${STAGE_LABEL[col.stage]}, ${col.total} tenders`} className="flex w-72 shrink-0 flex-col rounded-lg border border-ink15 bg-ink05">
            <header className="flex items-center justify-between px-3 py-2">
              <h2 className="text-[13px] font-semibold text-ink90">{STAGE_LABEL[col.stage]}</h2>
              <span className="rounded-full bg-ink15 px-2 py-0.5 text-[11px] text-ink70">{col.total}</span>
            </header>
            <ul className="flex-1 space-y-2 overflow-y-auto px-2 pb-2">
              {col.items.map((o) => (
                <li key={o.id}>
                  <a
                    href={bidHref(o.id)}
                    className="block rounded-md border border-ink15 bg-card p-3 transition hover:-translate-y-px hover:border-ink30 focus:outline-none focus-visible:ring-2 focus-visible:ring-accent/50"
                  >
                    <div className="font-mono text-[11px] text-ink50">{o.solicitation_number ?? "no number"}</div>
                    <h3 className="mt-0.5 line-clamp-2 text-[13px] font-semibold leading-tight text-ink90">{o.title}</h3>
                    <div className="mt-0.5 truncate text-xs text-ink60">{o.department ?? "—"}</div>
                    <div className="mt-2 flex flex-wrap gap-1">
                      <WaitingPills o={o} />
                      <SubmitPill label={o.classification} eligible={o.autonomous_eligible} />
                      <VerdictPill verdict={o.decision} />
                    </div>
                    <div className="mt-2 flex items-center justify-between gap-2">
                      <ClosingPill iso={o.closing_date} />
                      <span className="text-xs tabular-nums text-ink70">{money(o.estimated_value)}</span>
                    </div>
                  </a>
                </li>
              ))}
              {col.items.length === 0 && <li className="px-2 py-6 text-center text-xs text-ink50">Nothing here</li>}
              {col.total > col.items.length && (
                <li className="px-2 py-2 text-center text-xs">
                  <a className="text-accent hover:underline" href={hrefFor("opportunities", [], { stage: col.stage })}>
                    {col.total - col.items.length} more…
                  </a>
                </li>
              )}
            </ul>
          </section>
        ))}
      </div>
    </div>
  )
}
