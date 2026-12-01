"use client"

import { useState } from "react"
import { EmptyState, ErrorNote, Hash, Loading, Note, PageHeader, Panel, Pill } from "@/components/kit"
import { Button } from "@/components/ui/button"
import { Label as FieldLabel } from "@/components/ui/label"
import { api } from "@/lib/api"
import { fmtDateTime, words } from "@/lib/format"
import { bidHref, useQueryParams } from "@/lib/router"
import { useAction, useQuery } from "@/lib/use-api"
import type { OpportunityList } from "@/lib/types"

// The audit log: what the system and the people using it did. Append-only and tamper-evident (not
// tamper-proof). Visible to administrators only; anyone else sees the server's refusal.

/** A row of GET /audit (the backend names the time `occurred_at`). */
interface AuditRow {
  seq: number
  occurred_at: string
  event_type: string
  actor: string
  rfp_id: string | null
  subject: string | null
  detail: Record<string, unknown> | null
  row_hash: string | null
}

interface AuditList {
  events: AuditRow[]
  count: number
  limit: number
  offset: number
}

interface ChainCheck {
  intact: boolean
  problems: { bad_seq: number; reason: string }[]
}

// The event types the server accepts as a filter (govbid/safety/audit.py EVENT_TYPES).
const EVENT_TYPES = [
  "approval",
  "auth",
  "classification",
  "control_change",
  "decision",
  "document",
  "draft",
  "escalation",
  "ingestion",
  "job",
  "knowledge",
  "llm_call",
  "outbound",
  "pricing",
  "stage_change",
  "submission",
  "support",
  "system",
  "tenant",
  "tool_call",
  "webhook",
] as const

const PAGE = 50
const SELECT_CLASS =
  "h-9 rounded-md border border-ink15 bg-ink10 px-2 text-sm text-ink90 outline-none focus-visible:ring-2 focus-visible:ring-accent/50"

function ChainPanel() {
  const [result, setResult] = useState<{ check: ChainCheck; at: string } | null>(null)
  const verify = useAction(async () => api.get<ChainCheck>("/audit/verify"))

  return (
    <Panel
      title="Is the log intact?"
      aside={
        <Button
          size="sm"
          variant="outline"
          disabled={verify.busy}
          onClick={() =>
            void (async () => {
              const r = await verify.run()
              if (r) setResult({ check: r, at: new Date().toISOString() })
            })()
          }
        >
          {verify.busy ? "Checking…" : "Verify the chain"}
        </Button>
      }
    >
      <p className="text-[13px] text-ink70">
        The log is append-only: the system adds entries and never edits or deletes them. Each entry carries a hash that
        includes the one before it, so changing an old entry breaks the chain from that point on, and this check reports where.
        That makes tampering <span className="font-medium">evident</span>, not impossible: someone with direct access to the
        database could still change data, and the check can only catch what leaves the chain inconsistent.
      </p>
      {verify.error && <ErrorNote error={verify.error} className="mt-3" />}
      {result && (
        <div className="mt-3" role="status" aria-live="polite">
          {result.check.intact ? (
            <Note tone="ok">
              <span className="font-medium">Intact.</span> Every entry links correctly to the one before it. Checked{" "}
              {fmtDateTime(result.at)}.
            </Note>
          ) : (
            <Note tone="warn">
              <span className="font-medium">The chain is BROKEN.</span> Checked {fmtDateTime(result.at)}. The log was changed
              or damaged at:
              <ul className="mt-1 list-disc pl-5">
                {result.check.problems.map((p) => (
                  <li key={p.bad_seq}>
                    entry {p.bad_seq}: {p.reason}
                  </li>
                ))}
              </ul>
              Treat entries from there on as unreliable and tell whoever runs the system.
            </Note>
          )}
        </div>
      )}
    </Panel>
  )
}

export function ActivityPage() {
  const [params, setParams] = useQueryParams()
  const type = params.get("type") ?? ""
  const bid = params.get("bid") ?? ""
  const page = Math.max(0, Number(params.get("page") ?? 0) || 0)

  const bids = useQuery(() => api.get<OpportunityList>("/opportunities", { limit: 200, open_only: false }), [])
  const titles = new Map((bids.data?.opportunities ?? []).map((o) => [o.id, o.title]))

  const q = useQuery(
    () => api.get<AuditList>("/audit", { event_type: type, rfp_id: bid, limit: PAGE, offset: page * PAGE }),
    [type, bid, page],
  )
  const filtered = !!(type || bid)
  const events = q.data?.events ?? []
  const hasNext = (q.data?.events.length ?? 0) === PAGE

  return (
    <div className="mx-auto max-w-6xl space-y-5">
      <PageHeader
        title="Audit log"
        subtitle="What happened, who did it and when: every approval, setting change, send and agent action, newest first."
      />

      <ChainPanel />

      <form role="search" aria-label="Filter the audit log" onSubmit={(e) => e.preventDefault()} className="flex flex-wrap items-end gap-3 rounded-lg border border-ink15 bg-card p-3">
        <div className="grid gap-1">
          <FieldLabel htmlFor="a-type" className="text-xs text-ink60">
            Event type
          </FieldLabel>
          <select id="a-type" className={SELECT_CLASS} value={type} onChange={(e) => setParams({ type: e.target.value || undefined, page: undefined })}>
            <option value="">Any type</option>
            {EVENT_TYPES.map((t) => (
              <option key={t} value={t}>
                {words(t)}
              </option>
            ))}
          </select>
        </div>
        <div className="grid min-w-64 gap-1">
          <FieldLabel htmlFor="a-bid" className="text-xs text-ink60">
            Bid
          </FieldLabel>
          <select id="a-bid" className={SELECT_CLASS} value={bid} onChange={(e) => setParams({ bid: e.target.value || undefined, page: undefined })}>
            <option value="">Any bid</option>
            {bid && !titles.has(bid) && <option value={bid}>{bid}</option>}
            {(bids.data?.opportunities ?? []).map((o) => (
              <option key={o.id} value={o.id}>
                {o.title}
                {o.solicitation_number ? ` (${o.solicitation_number})` : ""}
              </option>
            ))}
          </select>
          {bids.error && <span className="text-xs text-warn">The list of bids could not be loaded: {bids.error.message}</span>}
        </div>
        {filtered && (
          <Button type="button" size="sm" variant="ghost" onClick={() => setParams({ type: undefined, bid: undefined, page: undefined })}>
            Clear filters
          </Button>
        )}
      </form>

      {q.loading && <Loading label="Loading the audit log" />}
      {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} />}

      {q.data && (
        <>
          <p className="text-xs text-ink60" aria-live="polite">
            {events.length === 0 ? "No entries" : `Entries ${page * PAGE + 1}–${page * PAGE + events.length}`}
            {q.refreshing && " · refreshing"}
          </p>
          {events.length === 0 ? (
            <div className="rounded-lg border border-ink15 bg-card">
              <EmptyState title={filtered ? "No entry matches these filters" : "The log is empty"}>
                {filtered ? "Loosen a filter, or clear them all." : "Entries are added as the system and its users act."}
              </EmptyState>
            </div>
          ) : (
            <div className="overflow-x-auto rounded-lg border border-ink15 bg-card">
              <table className="w-full text-left text-[13px]">
                <caption className="sr-only">Audit log entries, newest first</caption>
                <thead className="border-b border-ink15 text-xs text-ink60">
                  <tr>
                    <th scope="col" className="px-3 py-2 font-medium">No.</th>
                    <th scope="col" className="px-3 py-2 font-medium">Time</th>
                    <th scope="col" className="px-3 py-2 font-medium">Type</th>
                    <th scope="col" className="px-3 py-2 font-medium">Who</th>
                    <th scope="col" className="px-3 py-2 font-medium">Bid</th>
                    <th scope="col" className="px-3 py-2 font-medium">Subject and detail</th>
                    <th scope="col" className="px-3 py-2 font-medium">Hash</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-ink15">
                  {events.map((e) => (
                    <tr key={e.seq} className="align-top">
                      <td className="px-3 py-2.5 font-mono text-xs text-ink60">{e.seq}</td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-xs text-ink80">{fmtDateTime(e.occurred_at)}</td>
                      <td className="px-3 py-2.5">
                        <Pill>{words(e.event_type)}</Pill>
                      </td>
                      <td className="max-w-48 break-words px-3 py-2.5 text-xs text-ink80">{e.actor}</td>
                      <td className="max-w-48 px-3 py-2.5 text-xs">
                        {e.rfp_id ? (
                          <a href={bidHref(e.rfp_id)} className="text-accent hover:underline">
                            {titles.get(e.rfp_id) ?? `${e.rfp_id.slice(0, 8)}…`}
                          </a>
                        ) : (
                          <span className="text-ink50">—</span>
                        )}
                      </td>
                      <td className="max-w-md px-3 py-2.5">
                        <div className="break-words text-ink90">{e.subject ?? <span className="text-ink50">no subject</span>}</div>
                        {e.detail && Object.keys(e.detail).length > 0 && (
                          <details className="mt-1">
                            <summary className="cursor-pointer text-xs text-ink60">Detail</summary>
                            {/* Rendered as plain text, never as HTML. */}
                            <pre className="mt-1 max-h-72 overflow-auto whitespace-pre-wrap break-words rounded bg-ink10 p-2 font-mono text-[11px] text-ink80">
                              {JSON.stringify(e.detail, null, 2)}
                            </pre>
                          </details>
                        )}
                      </td>
                      <td className="px-3 py-2.5">
                        <Hash value={e.row_hash} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {(page > 0 || hasNext) && (
            <nav aria-label="Pages" className="flex items-center justify-between">
              <Button size="sm" variant="outline" disabled={page === 0} onClick={() => setParams({ page: page - 1 ? String(page - 1) : undefined })}>
                Newer
              </Button>
              <span className="text-xs text-ink60">Page {page + 1}</span>
              <Button size="sm" variant="outline" disabled={!hasNext} onClick={() => setParams({ page: String(page + 1) })}>
                Older
              </Button>
            </nav>
          )}
        </>
      )}
    </div>
  )
}
