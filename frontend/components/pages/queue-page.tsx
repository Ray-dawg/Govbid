"use client"

import { useState } from "react"
import { toast } from "sonner"
import { ApprovalCard } from "@/components/approval-card"
import { EmptyState, ErrorNote, Loading, PageHeader, Panel, Pill } from "@/components/kit"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { api } from "@/lib/api"
import { ago, words } from "@/lib/format"
import { bidHref } from "@/lib/router"
import { useSystem } from "@/lib/system"
import { useAction, useQuery } from "@/lib/use-api"
import type { Approval, Escalation } from "@/lib/types"
import { useRole, VIEWER_REASON } from "@/lib/session"

// Everything that is waiting on a person, in one place: decisions (each bound to the exact version being
// decided) and items the system will not continue on its own.

export function QueuePage() {
  const system = useSystem()
  const q = useQuery(
    async () => {
      const [a, e, bids] = await Promise.all([
        api.get<{ approvals: Approval[] }>("/approvals"),
        api.get<{ escalations: Escalation[] }>("/escalations"),
        api.get<{ opportunities: { id: string; title: string; solicitation_number: string | null }[] }>("/opportunities", {
          needs_you: true,
          limit: 200,
          open_only: false,
        }),
      ])
      const titles = new Map(bids.opportunities.map((b) => [b.id, b]))
      // A decision must never be shown without saying which tender it is about: look up any that the list missed.
      const missing = [...new Set(a.approvals.map((x) => x.rfp_id))].filter((id) => !titles.has(id))
      await Promise.all(
        missing.map(async (id) => {
          const d = await api.get<{ bid: { id: string; title: string; solicitation_number: string | null } }>(`/bids/${id}`)
          titles.set(id, d.bid)
        }),
      )
      return { approvals: a.approvals, escalations: e.escalations, titles }
    },
    [],
    { pollMs: 20_000 },
  )

  const refresh = async () => {
    await Promise.all([q.reload(), system.reload()])
  }

  if (q.loading) return <Loading label="Loading what is waiting on you" />
  if (q.error && !q.data) return <ErrorNote error={q.error} onRetry={() => void q.reload()} />
  const data = q.data!
  const nothing = !data.approvals.length && !data.escalations.length

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <PageHeader
        title="Needs you"
        subtitle="Decisions are yours. The system stops at each one and does not continue until you decide."
      />
      {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} />}
      {nothing && (
        <Panel>
          <EmptyState title="Nothing is waiting on you">
            When a tender needs a go / no-go, a draft needs review, a bid is ready for its final approval, or the system
            cannot continue by itself, it appears here.
          </EmptyState>
        </Panel>
      )}

      {!!data.approvals.length && (
        <section aria-labelledby="decisions" className="space-y-3">
          <h2 id="decisions" className="text-sm font-semibold text-ink90">
            Decisions <span className="font-normal text-ink60">({data.approvals.length})</span>
          </h2>
          {data.approvals.map((a) => (
            <ApprovalCard
              key={a.id}
              approval={a}
              bidTitle={data.titles.get(a.rfp_id)?.title ?? "Tender"}
              solicitation={data.titles.get(a.rfp_id)?.solicitation_number}
              onDone={() => void refresh()}
            />
          ))}
        </section>
      )}

      {!!data.escalations.length && (
        <section aria-labelledby="items" className="space-y-3">
          <h2 id="items" className="text-sm font-semibold text-ink90">
            Items for a person <span className="font-normal text-ink60">({data.escalations.length})</span>
          </h2>
          {data.escalations.map((e) => (
            <EscalationCard key={e.id} item={e} onDone={() => void refresh()} />
          ))}
        </section>
      )}
    </div>
  )
}

const SERIOUS = new Set(["submission_failed", "submission_uncertain", "submission_too_late", "tender_cancelled", "tender_closed"])

export function EscalationCard({ item, onDone }: { item: Escalation; onDone: () => void }) {
  const [open, setOpen] = useState(false)
  const [resolution, setResolution] = useState("")
  const { canWork } = useRole()
  const resolve = useAction(async () => {
    await api.post(`/escalations/${item.id}/resolve`, { resolution: resolution.trim() })
    toast.success("Marked as dealt with. If this bid is opted in to automatic running, work on it may resume.")
    onDone()
  })

  return (
    <article className="rounded-lg border border-ink15 bg-card p-4" aria-label={`${words(item.kind)}: ${item.title}`}>
      <div className="flex flex-wrap items-center gap-2">
        <Pill tone={SERIOUS.has(item.kind) ? "warn" : "accent"}>{words(item.kind)}</Pill>
        <span className="text-xs text-ink50">raised {ago(item.created_at)} by {item.raised_by}</span>
      </div>
      <a href={bidHref(item.rfp_id)} className="mt-1.5 block truncate text-sm font-semibold text-ink95 hover:text-accent">
        {item.title}
        {item.solicitation_number && <span className="ml-2 font-mono text-[11px] font-normal text-ink50">{item.solicitation_number}</span>}
      </a>
      <p className="mt-1 whitespace-pre-wrap text-[13px] text-ink80">{item.reason}</p>
      <p className="mt-1 text-xs text-ink50">The system will not move this bid on its own until a person deals with this.</p>

      {open ? (
        <div className="mt-3 space-y-2">
          <label htmlFor={`res-${item.id}`} className="text-[13px] text-ink80">
            What did you do, and why? (kept on the record)
          </label>
          <p className="text-xs text-ink60">
            Saving this lets the system carry on with this bid. If it is opted in to automatic running, that restarts; it still stops at every
            approval you must give.
          </p>
          <Textarea id={`res-${item.id}`} rows={3} value={resolution} onChange={(e) => setResolution(e.target.value)} autoFocus />
          {resolve.error && <ErrorNote error={resolve.error} />}
          <div className="flex gap-2">
            <Button size="sm" disabled={!resolution.trim() || resolve.busy} onClick={() => void resolve.run()}>
              {resolve.busy ? "Saving…" : "Mark as dealt with"}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
          </div>
        </div>
      ) : (
        <div className="mt-3 flex gap-2">
          <Button size="sm" variant="outline" asChild>
            <a href={bidHref(item.rfp_id)}>Open the bid</a>
          </Button>
          <Button size="sm" variant="outline" disabled={!canWork} title={canWork ? undefined : VIEWER_REASON} onClick={() => setOpen(true)}>
            Deal with it…
          </Button>
        </div>
      )}
    </article>
  )
}
