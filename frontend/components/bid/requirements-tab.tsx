"use client"

import { useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { Quote } from "@/components/bid/shared-bid"
import { EmptyState, ErrorNote, Loading, Note, Panel, Pill } from "@/components/kit"
import { Button } from "@/components/ui/button"
import { api } from "@/lib/api"
import { ago, fmtDateTime } from "@/lib/format"
import { useAction, useQuery } from "@/lib/use-api"
import type { Requirement } from "@/lib/types"
import { useRole, VIEWER_REASON } from "@/lib/session"

interface ExtractionRecord {
  id: string
  status: "complete" | "incomplete"
  note: string
  rules_count: number
  model_count: number
  rejected_count: number
  windows_total: number
  windows_done: number
  created_by: string
  created_at: string
}

interface RequirementsResponse {
  requirements: Requirement[]
  count: number
  extraction: ExtractionRecord | null
}

const GROUPS: { type: Requirement["requirement_type"]; title: string; blurb: string }[] = [
  { type: "mandatory", title: "Mandatory", blurb: "A bid that does not meet one of these is not compliant." },
  { type: "rated", title: "Rated", blurb: "Scored by the buyer; the weight is the tender's own." },
  { type: "informational", title: "Informational", blurb: "Context the tender gives; nothing to meet." },
]

const ORIGIN: Record<Requirement["origin"], { text: string; tone: "muted" | "accent"; title: string }> = {
  rules: {
    text: "Found by rules",
    tone: "muted",
    title: "Found by fixed rules reading the tender text. The quotation below is from the tender.",
  },
  model: {
    text: "Found by the model",
    tone: "accent",
    title: "Found by the language model. Kept only because its quotation appears word for word in the tender. The model's reading, not a verified fact.",
  },
  agent: { text: "Written by an agent", tone: "accent", title: "Written by an agent during decomposition. The model's work; check it against the tender." },
  manual: { text: "Entered by a person", tone: "muted", title: "Entered by a person." },
}

const WAIT_MS = 90_000

export function RequirementsTab({ bidId }: { bidId: string }) {
  // After "read again" the work runs in the background: ask again every few seconds until a newer extraction
  // record appears (or give up waiting, and say so).
  const [watchingFrom, setWatchingFrom] = useState<string | null | undefined>(undefined)
  const [gaveUp, setGaveUp] = useState(false)
  const { canWork } = useRole()
  const waiting = watchingFrom !== undefined
  const q = useQuery(() => api.get<RequirementsResponse>(`/bids/${encodeURIComponent(bidId)}/requirements`), [bidId], {
    pollMs: waiting ? 3000 : undefined,
  })
  const startedAt = useRef(0)

  useEffect(() => {
    if (!waiting || !q.data) return
    if ((q.data.extraction?.id ?? null) !== watchingFrom) {
      setWatchingFrom(undefined)
      toast.success("The requirements were read again.")
    } else if (Date.now() - startedAt.current > WAIT_MS) {
      setWatchingFrom(undefined)
      setGaveUp(true)
    }
  }, [q.data, waiting, watchingFrom])

  const extract = useAction(async () => {
    await api.post(`/bids/${encodeURIComponent(bidId)}/requirements/extract`, { use_model: false })
    setGaveUp(false)
    startedAt.current = Date.now()
    setWatchingFrom(q.data?.extraction?.id ?? null)
  })

  if (q.loading) return <Loading label="Loading requirements" />
  if (q.error && !q.data) return <ErrorNote error={q.error} onRetry={() => void q.reload()} />
  const data = q.data!
  const ex = data.extraction

  return (
    <div className="space-y-4">
      {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} />}

      <Panel
        title="How these were found"
        aside={
          <Button size="sm" variant="outline" disabled={extract.busy || waiting || !canWork} title={canWork ? undefined : VIEWER_REASON} onClick={() => void extract.run()}>
            {extract.busy ? "Starting…" : waiting ? "Reading…" : "Read the requirements again"}
          </Button>
        }
      >
        <div className="space-y-2 text-[13px] text-ink80">
          {ex ? (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <Pill tone={ex.status === "complete" ? "ok" : "warn"}>
                  {ex.status === "complete" ? "Extraction complete" : "Extraction incomplete"}
                </Pill>
                <span className="text-ink60">
                  last run {ago(ex.created_at)} ({fmtDateTime(ex.created_at)}) by {ex.created_by}
                </span>
              </div>
              {ex.note && <p className="whitespace-pre-wrap">{ex.note}</p>}
              <dl className="grid grid-cols-2 gap-x-6 gap-y-0.5 text-ink70 sm:grid-cols-4">
                <Count k="found by rules" v={ex.rules_count} />
                <Count k="kept from the model" v={ex.model_count} />
                <Count k="model items dropped" v={ex.rejected_count} />
                <Count k="windows read" v={`${ex.windows_done} of ${ex.windows_total}`} />
              </dl>
              {ex.status === "incomplete" && (
                <Note tone="warn">
                  Incomplete means some of the tender was not read, so this list may be missing requirements. Do not treat it
                  as the whole tender.
                </Note>
              )}
            </>
          ) : (
            <p className="text-ink70">The requirements have not been extracted from this tender yet.</p>
          )}
          <p className="text-ink60">
            Rules find requirements by their wording. A language model may also propose some, but a model-found item is only
            kept if the quotation it gives is found <strong>word for word</strong> in the tender; anything else is dropped and
            counted above. Reading again here uses the rules only and spends nothing.
          </p>
          {extract.error && <ErrorNote error={extract.error} />}
          {waiting && (
            <p role="status" className="text-ink70">
              Reading the tender in the background. This page updates when it finishes.
            </p>
          )}
          {gaveUp && (
            <Note tone="accent">
              It has been started, but no new result has appeared yet. It may still be running (or it may have failed, which
              the server logs). Check again in a moment.
              <Button size="sm" variant="outline" className="ml-2" onClick={() => void q.reload()}>
                Check now
              </Button>
            </Note>
          )}
        </div>
      </Panel>

      {data.requirements.length === 0 ? (
        <Panel>
          <EmptyState title="No requirements recorded">
            {ex
              ? "The last extraction found none. If documents are missing or unreadable, see the Documents tab: nothing can be extracted from a document that was not read."
              : "Run the extraction above once the tender's documents have been read."}
          </EmptyState>
        </Panel>
      ) : (
        GROUPS.map((g) => {
          const items = data.requirements.filter((r) => r.requirement_type === g.type)
          if (!items.length) return null
          return (
            <section key={g.type} aria-labelledby={`req-${g.type}`} className="space-y-2">
              <div>
                <h2 id={`req-${g.type}`} className="text-sm font-semibold text-ink90">
                  {g.title} <span className="font-normal text-ink60">({items.length})</span>
                </h2>
                <p className="text-xs text-ink60">{g.blurb}</p>
              </div>
              <ul className="space-y-2">
                {items.map((r) => (
                  <RequirementRow key={r.id} r={r} />
                ))}
              </ul>
            </section>
          )
        })
      )}
    </div>
  )
}

function Count({ k, v }: { k: string; v: number | string }) {
  return (
    <div>
      <dt className="text-[11px] text-ink50">{k}</dt>
      <dd className="tabular-nums text-ink90">{v}</dd>
    </div>
  )
}

function RequirementRow({ r }: { r: Requirement }) {
  const o = ORIGIN[r.origin] ?? { text: r.origin, tone: "muted" as const, title: "" }
  const source = [r.source_label, r.source_page != null ? `page ${r.source_page}` : null].filter(Boolean).join(", ")
  return (
    <li className="rounded-lg border border-ink15 bg-card p-3">
      <div className="flex flex-wrap items-center gap-2">
        {r.section_number && <span className="font-mono text-xs text-ink70">{r.section_number}</span>}
        {r.criterion_id && r.criterion_id !== r.section_number && <span className="font-mono text-xs text-ink50">{r.criterion_id}</span>}
        <Pill tone={o.tone} title={o.title}>
          {o.text}
        </Pill>
        <Pill title="The category given to this requirement">{r.category}</Pill>
        {r.weight != null && <Pill title="Weight or points the tender gives this item">weight {r.weight}</Pill>}
      </div>
      {r.title && <h3 className="mt-1.5 text-[13px] font-medium text-ink95">{r.title}</h3>}
      {r.description && <p className="mt-0.5 whitespace-pre-wrap break-words text-[13px] text-ink80">{r.description}</p>}
      {r.source_quote ? (
        <Quote source={<>From the tender{source ? `: ${source}` : " (source not recorded)"}. Quoted word for word.</>}>{r.source_quote}</Quote>
      ) : (
        <p className="mt-1.5 text-xs text-ink50">No quotation is recorded for this item{r.origin === "agent" || r.origin === "manual" ? ", so it is not tied to a passage of the tender" : ""}.</p>
      )}
    </li>
  )
}
