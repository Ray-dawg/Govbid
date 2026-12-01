"use client"

import { useState, type ReactNode } from "react"
import { toast } from "sonner"
import { announceBidChanged, ExternalLink, SelectField } from "@/components/bid/shared-bid"
import { JobWatch } from "@/components/bid/shared-job"
import { ClosingPill } from "@/components/opportunity-bits"
import { EmptyState, ErrorNote, Loading, Note, Panel, Pill } from "@/components/kit"
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label as FieldLabel } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { api } from "@/lib/api"
import { ago, duration, fmtDate, fmtDateTime, money, STAGE_LABEL, words } from "@/lib/format"
import { useSystem } from "@/lib/system"
import { useAction, useQuery, type QueryState } from "@/lib/use-api"
import type { Deadline, Tracking } from "@/lib/types"
import { useRole, VIEWER_REASON } from "@/lib/session"

const STATE_TEXT: Record<string, string> = {
  awaiting_acknowledgement: "Submitted. Waiting for the buyer to acknowledge it.",
  acknowledged: "Acknowledged. The buyer has confirmed it received the bid.",
  shortlisted: "Shortlisted by the buyer.",
  won: "Won. A person recorded that the bid was awarded to us.",
  lost: "Lost. A person recorded that the bid was not successful.",
  buyer_cancelled: "The buyer cancelled the tender.",
  withdrawn: "Withdrawn. The bid was withdrawn.",
}

const KIND_TEXT: Record<string, string> = {
  acknowledged: "Buyer acknowledged the bid",
  clarification_requested: "Buyer asked for a clarification",
  shortlisted: "Shortlisted",
  won: "Won",
  lost: "Lost",
  buyer_cancelled: "Buyer cancelled the tender",
  withdrawn: "Withdrawn",
  note: "Note",
  award_notice_found: "Award notice found (a lead)",
}

const SOURCE_TEXT: Record<string, string> = {
  operator: "recorded by a person",
  feed: "found by the system in the CanadaBuys feed",
  award_notice: "found by the system in a published award notice",
}

const RECORDABLE = [
  "acknowledged",
  "clarification_requested",
  "shortlisted",
  "won",
  "lost",
  "buyer_cancelled",
  "withdrawn",
  "note",
] as const

/** What closes the bid's tracking: a terminal answer. */
const CLOSING_KINDS = ["won", "lost", "buyer_cancelled", "withdrawn"]

export function TrackingTab({ bidId }: { bidId: string }) {
  const system = useSystem()
  const q = useQuery(() => api.get<Tracking>(`/bids/${encodeURIComponent(bidId)}/tracking`), [bidId])
  const deadlines = useQuery(() => api.get<{ deadlines: Deadline[] }>("/tracking/deadlines"), [bidId], { pollMs: 60_000 })

  if (q.loading) return <Loading label="Loading tracking" />
  if (q.error && !q.data) return <ErrorNote error={q.error} onRetry={() => void q.reload()} />
  const t = q.data!

  const refresh = async () => {
    announceBidChanged(bidId)
    await Promise.all([q.reload(), system.reload()])
  }

  return (
    <div className="space-y-4">
      {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} />}
      {!t.submitted ? (
        <NotSubmitted t={t} deadlines={deadlines} bidId={bidId} />
      ) : (
        <>
          <Panel title="Where it stands">
            <div className="space-y-1.5 text-[13px]">
              <div className="flex flex-wrap items-center gap-2">
                <Pill tone={t.state === "won" ? "ok" : ["lost", "buyer_cancelled", "withdrawn"].includes(t.state) ? "warn" : "accent"}>
                  {words(t.state)}
                </Pill>
                {t.closed && <Pill title="A final answer has been recorded">Tracking closed</Pill>}
              </div>
              <p className="text-ink90">{STATE_TEXT[t.state] ?? words(t.state)}</p>
              {t.acknowledged_at && <p className="text-ink60">Acknowledged {fmtDateTime(t.acknowledged_at)}.</p>}
              <p className="text-xs text-ink50">
                The system never decides a win or a loss. Only what a person records here, or what the buyer&apos;s own feed says
                about a cancellation, changes this.
              </p>
            </div>
          </Panel>

          <Timeline t={t} />
          <AwardLeads t={t} />
          <RecordOutcome bidId={bidId} closed={t.closed} onDone={refresh} />
        </>
      )}
      <IntelPanel bidId={bidId} submitted={t.submitted} />
    </div>
  )
}

// ------------------------------------------------------------------------------------ not submitted

function NotSubmitted({ t, deadlines, bidId }: { t: Tracking; deadlines: QueryState<{ deadlines: Deadline[] }>; bidId: string }) {
  const mine = deadlines.data?.deadlines.find((d) => d.rfp_id === bidId) ?? null
  return (
    <Panel title="Not submitted yet">
      <div className="space-y-3 text-[13px] text-ink80">
        <p>
          This bid is at the <strong>{STAGE_LABEL[t.stage]}</strong> stage. What happened after submission (acknowledgement,
          shortlist, award) is recorded once the bid has been submitted; there is nothing to record yet.
        </p>
        {deadlines.error && <ErrorNote error={deadlines.error} onRetry={() => void deadlines.reload()} />}
        {deadlines.loading && <p className="text-ink60">Loading the deadline…</p>}
        {mine && (
          <div className="space-y-1.5 rounded-md border border-ink15 p-3">
            <div className="flex flex-wrap items-center gap-2">
              <ClosingPill iso={mine.closing_at} />
              <span className="text-ink60">closes {fmtDateTime(mine.closing_at)}</span>
            </div>
            <p>
              {mine.closed
                ? "The closing time has passed."
                : `Time left: ${duration(mine.hours_left * 3600)}.`}
            </p>
            {mine.waiting_on.length > 0 ? (
              <div>
                <p className="text-ink60">Waiting on:</p>
                <ul className="list-disc pl-5">
                  {mine.waiting_on.map((w, i) => (
                    <li key={i}>{w}</li>
                  ))}
                </ul>
              </div>
            ) : (
              <p className="text-ink60">Nothing is waiting on a person right now.</p>
            )}
          </div>
        )}
        {!mine && deadlines.data && (
          <p className="text-ink60">
            This bid is not in the deadline list: it may have no closing time, or it is no longer being tracked.
          </p>
        )}
      </div>
    </Panel>
  )
}

// ----------------------------------------------------------------------------------------- timeline

function Timeline({ t }: { t: Tracking }) {
  return (
    <Panel title={`Timeline (${t.timeline.length})`}>
      {t.timeline.length === 0 ? (
        <EmptyState title="Nothing recorded yet">
          When the buyer replies, or you hear anything, record it below. The system records only facts it can find itself
          (a cancelled tender, a published award notice).
        </EmptyState>
      ) : (
        <ol className="space-y-3">
          {t.timeline.map((e) => (
            <li key={e.id} className="border-l-2 border-ink15 pl-3 text-[13px]">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium text-ink95">{KIND_TEXT[e.kind] ?? words(e.kind)}</span>
                <Pill tone={e.source === "operator" ? "muted" : "accent"}>{SOURCE_TEXT[e.source] ?? e.source}</Pill>
              </div>
              <p className="text-xs text-ink60">
                {fmtDateTime(e.occurred_at)} · by {e.recorded_by} · entered {ago(e.created_at)}
              </p>
              {e.reference && (
                <p className="text-ink80">
                  <span className="text-ink60">Reference: </span>
                  <span className="break-all">{e.reference}</span>
                </p>
              )}
              {e.note && <p className="whitespace-pre-wrap break-words text-ink80">{e.note}</p>}
            </li>
          ))}
        </ol>
      )}
    </Panel>
  )
}

function sameNameText(v: boolean | null): string {
  if (v === true) return "The vendor's name matches our legal name."
  if (v === false) return "The vendor's name does not match our legal name."
  return "The vendor's name cannot be compared with ours (one of the names is missing)."
}

function AwardLeads({ t }: { t: Tracking }) {
  if (t.award_notices.length === 0) return null
  return (
    <Panel title={`Award notices found (${t.award_notices.length})`} tone="accent">
      <p className="mb-3 text-[13px] font-medium text-ink90">
        This is a lead, not a verdict. Read the notice yourself, then record the outcome below.
      </p>
      <ul className="space-y-3">
        {t.award_notices.map((a) => (
          <li key={a.id} className="rounded-md border border-ink15 p-3 text-[13px]">
            <dl className="grid gap-x-6 gap-y-0.5 sm:grid-cols-2">
              <div className="flex gap-2">
                <dt className="text-ink60">Vendor</dt>
                <dd className="text-ink95">{a.vendor_name ?? "—"}</dd>
              </div>
              <div className="flex gap-2">
                <dt className="text-ink60">Value</dt>
                <dd className="text-ink95">{money(a.award_value)}</dd>
              </div>
              <div className="flex gap-2">
                <dt className="text-ink60">Award date</dt>
                <dd className="text-ink95">{fmtDate(a.award_date)}</dd>
              </div>
              <div className="flex gap-2">
                <dt className="text-ink60">Notice</dt>
                <dd>{a.source_url ? <ExternalLink href={a.source_url}>Open the notice</ExternalLink> : "—"}</dd>
              </div>
            </dl>
            <p className="mt-1.5 text-ink80">{sameNameText(a.same_name_as_ours)}</p>
            <p className="mt-0.5 text-xs text-ink50">
              Names can be spelled differently, and a joint venture names someone else, so a difference does not mean we lost.
            </p>
          </li>
        ))}
      </ul>
    </Panel>
  )
}

// --------------------------------------------------------------------------------- record an outcome

function RecordOutcome({ bidId, closed, onDone }: { bidId: string; closed: boolean; onDone: () => Promise<void> }) {
  const [kind, setKind] = useState<string>("acknowledged")
  const [reference, setReference] = useState("")
  const [note, setNote] = useState("")
  const [when, setWhen] = useState("")
  const [confirming, setConfirming] = useState(false)
  const { canWork } = useRole()

  const save = useAction(async () => {
    const body: Record<string, unknown> = { kind }
    if (reference.trim()) body.reference = reference.trim()
    if (note.trim()) body.note = note.trim()
    if (when) {
      const d = new Date(when)
      if (!Number.isNaN(d.getTime())) body.occurred_at = d.toISOString()
    }
    await api.post(`/bids/${encodeURIComponent(bidId)}/outcome`, body)
    toast.success("Recorded.")
    setReference("")
    setNote("")
    setWhen("")
    await onDone()
  })

  const closes = CLOSING_KINDS.includes(kind)

  return (
    <Panel title="Record what happened">
      <form
        className="grid max-w-2xl gap-3"
        onSubmit={(e) => {
          e.preventDefault()
          if (closes) setConfirming(true)
          else void save.run()
        }}
      >
        <p className="text-[13px] text-ink70">
          Record what the buyer told you or what you saw. A reference (an email, a notice number) or a note is required; the
          record keeps who entered it and when. Entries are added to the timeline and are not edited afterwards.
        </p>
        {closed && (
          <Note tone="accent">
            A final answer is already recorded. You can still add a note or a correction; the latest final answer from a person
            is the one that counts.
          </Note>
        )}
        <SelectField
          id="out-kind"
          label="What happened"
          value={kind}
          onChange={setKind}
          options={RECORDABLE.map((k) => [k, KIND_TEXT[k]] as [string, string])}
        />
        <div className="grid gap-1">
          <FieldLabel htmlFor="out-ref" className="text-xs text-ink60">
            Reference (an email subject, notice number, contract number)
          </FieldLabel>
          <Input id="out-ref" value={reference} maxLength={200} onChange={(e) => setReference(e.target.value)} />
        </div>
        <div className="grid gap-1">
          <FieldLabel htmlFor="out-note" className="text-xs text-ink60">
            Note: what you saw or were told
          </FieldLabel>
          <Textarea id="out-note" rows={3} value={note} maxLength={4000} onChange={(e) => setNote(e.target.value)} />
        </div>
        <div className="grid gap-1">
          <FieldLabel htmlFor="out-when" className="text-xs text-ink60">
            When it happened (optional; leave empty for now)
          </FieldLabel>
          <Input id="out-when" type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} className="max-w-64" />
        </div>
        {save.error && <ErrorNote error={save.error} />}
        <div>
          <Button type="submit" disabled={save.busy || !canWork} title={canWork ? undefined : VIEWER_REASON}>
            {save.busy ? "Recording…" : closes ? "Record and close…" : "Record"}
          </Button>
        </div>
      </form>

      <AlertDialog open={confirming} onOpenChange={setConfirming}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Record “{KIND_TEXT[kind]}”?</AlertDialogTitle>
            <AlertDialogDescription>
              This is a final answer: it closes this bid&apos;s tracking, and the system stops watching it for new outcomes.
              It is written to the timeline under your name and cannot be edited or deleted afterwards (you could only add a
              later entry). Only record it if you have seen it in writing from the buyer or on a published notice.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Not yet</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                setConfirming(false)
                void save.run()
              }}
            >
              Record “{KIND_TEXT[kind]}”
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Panel>
  )
}

// ------------------------------------------------------------------------------------------- intel

interface IntelPackage {
  similar_awards?: { contract_number?: string | null; title: string; vendor: string; value?: number | null; date?: string | null; department?: string | null; similarity_score?: number | null }[]
  incumbent_info?: { current_vendor?: string | null; contract_value?: number | null; contract_end_date?: string | null; renewal_count?: number | null; relationship_strength?: string | null } | null
  buyer_profile?: { department?: string | null; annual_procurement_volume?: number | null; preferred_methods?: string[]; avg_contract_duration_months?: number | null } | null
  pricing_benchmarks?: { sample_size: number; median?: number | null; mean?: number | null; p25?: number | null; p75?: number | null; min?: number | null; max?: number | null; trend_direction?: string | null } | null
  competitive_landscape?: { company: string; win_count: number; total_value?: number | null; avg_value?: number | null; naics_codes?: string[] }[]
  market_trends?: { trend: string; direction: string; evidence: string }[]
  strategic_insights?: string
  data_as_of?: string
  low_confidence?: boolean
  injection_suspected?: boolean
}

interface IntelRow {
  id: string
  package: IntelPackage
  model: string
  created_at: string
  requested_by: string
}

function IntelPanel({ bidId, submitted }: { bidId: string; submitted: boolean }) {
  const q = useQuery(() => api.get<{ intel: IntelRow | null; advisory: boolean }>(`/bids/${encodeURIComponent(bidId)}/intel`), [bidId])
  const [jobId, setJobId] = useState<string | null>(null)
  const { canWork } = useRole()
  const request = useAction(async () => {
    const r = await api.post<{ job_id: string; created: boolean }>(`/bids/${encodeURIComponent(bidId)}/intel`)
    setJobId(r.job_id)
  })

  return (
    <Panel
      title="Competitive intelligence"
      aside={
        submitted ? (
          <Button size="sm" variant="outline" disabled={request.busy || !!jobId || !canWork} title={canWork ? undefined : VIEWER_REASON} onClick={() => void request.run()}>
            {request.busy ? "Asking…" : q.data?.intel ? "Ask for a fresh report" : "Ask for a report"}
          </Button>
        ) : undefined
      }
    >
      <div className="space-y-3 text-[13px]">
        <Note tone="accent">
          <strong>Advisory only. Nothing in drafting, pricing or decisions uses this.</strong> It is written by a language model
          from published award data, which can lag by weeks and can be wrong. Read it as a lead, not as fact.
        </Note>
        {!submitted && <p className="text-ink60">A report can be asked for once the bid has been submitted.</p>}
        {request.error && <ErrorNote error={request.error} />}
        {jobId && (
          <JobWatch
            jobId={jobId}
            label="Intelligence report"
            onFinished={() => {
              void q.reload()
            }}
          />
        )}
        {q.loading && <Loading label="Loading the report" />}
        {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} />}
        {q.data && !q.data.intel && !q.loading && <p className="text-ink60">No report has been made for this bid.</p>}
        {q.data?.intel && <IntelReport row={q.data.intel} />}
      </div>
    </Panel>
  )
}

function Block({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-1">
      <h3 className="text-xs font-semibold uppercase tracking-wide text-ink60">{title}</h3>
      {children}
    </section>
  )
}

function Row({ k, v }: { k: string; v: ReactNode }) {
  return (
    <div className="flex gap-2">
      <dt className="text-ink60">{k}</dt>
      <dd className="text-ink90">{v}</dd>
    </div>
  )
}

function IntelReport({ row }: { row: IntelRow }) {
  const p = row.package ?? {}
  const pb = p.pricing_benchmarks
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <Pill tone="accent" title="Produced by a language model; not verified">
          Written by the model ({row.model})
        </Pill>
        <span className="text-ink60">
          made {fmtDateTime(row.created_at)} · award data as of {p.data_as_of ?? "—"}
        </span>
      </div>
      {p.injection_suspected && (
        <Note tone="warn">
          <strong>Warning:</strong> the model reported that text it read may have tried to give it instructions. Treat this
          report with extra suspicion.
        </Note>
      )}
      {p.low_confidence && (
        <Note tone="warn">Low confidence: some figures rest on fewer than five awards.</Note>
      )}

      {p.strategic_insights && (
        <Block title="Strategic insights (the model's view)">
          <p className="whitespace-pre-wrap text-ink80">{p.strategic_insights}</p>
        </Block>
      )}

      {pb && (
        <Block title={`Pricing benchmarks (from ${pb.sample_size} award${pb.sample_size === 1 ? "" : "s"})`}>
          <dl className="grid gap-x-6 gap-y-0.5 sm:grid-cols-3">
            <Row k="Median" v={money(pb.median)} />
            <Row k="Mean" v={money(pb.mean)} />
            <Row k="25th percentile" v={money(pb.p25)} />
            <Row k="75th percentile" v={money(pb.p75)} />
            <Row k="Lowest" v={money(pb.min)} />
            <Row k="Highest" v={money(pb.max)} />
            <Row k="Trend" v={pb.trend_direction ?? "—"} />
          </dl>
        </Block>
      )}

      {p.incumbent_info && (
        <Block title="Incumbent">
          <dl className="grid gap-x-6 gap-y-0.5 sm:grid-cols-2">
            <Row k="Current vendor" v={p.incumbent_info.current_vendor ?? "—"} />
            <Row k="Contract value" v={money(p.incumbent_info.contract_value)} />
            <Row k="Contract ends" v={p.incumbent_info.contract_end_date ?? "—"} />
            <Row k="Renewals" v={p.incumbent_info.renewal_count ?? "—"} />
            <Row k="Relationship" v={p.incumbent_info.relationship_strength ?? "—"} />
          </dl>
        </Block>
      )}

      {p.buyer_profile && (
        <Block title="Buyer">
          <dl className="grid gap-x-6 gap-y-0.5 sm:grid-cols-2">
            <Row k="Department" v={p.buyer_profile.department ?? "—"} />
            <Row k="Annual procurement" v={money(p.buyer_profile.annual_procurement_volume)} />
            <Row k="Usual methods" v={p.buyer_profile.preferred_methods?.length ? p.buyer_profile.preferred_methods.join(", ") : "—"} />
            <Row k="Average contract" v={p.buyer_profile.avg_contract_duration_months != null ? `${p.buyer_profile.avg_contract_duration_months} months` : "—"} />
          </dl>
        </Block>
      )}

      {!!p.similar_awards?.length && (
        <Block title={`Similar awards (${p.similar_awards.length})`}>
          <ul className="space-y-1.5">
            {p.similar_awards.map((a, i) => (
              <li key={i} className="rounded border border-ink15 px-2.5 py-1.5">
                <div className="text-ink95">{a.title}</div>
                <div className="text-xs text-ink60">
                  {a.vendor} · {money(a.value)} · {a.date ?? "no date"}
                  {a.department ? ` · ${a.department}` : ""}
                  {a.contract_number ? ` · ${a.contract_number}` : ""}
                  {a.similarity_score != null ? ` · similarity ${Math.round(a.similarity_score * 100)}%` : ""}
                </div>
              </li>
            ))}
          </ul>
        </Block>
      )}

      {!!p.competitive_landscape?.length && (
        <Block title="Competitive landscape">
          <ul className="space-y-1">
            {p.competitive_landscape.map((c, i) => (
              <li key={i} className="text-ink80">
                <span className="text-ink95">{c.company}</span>: {c.win_count} win{c.win_count === 1 ? "" : "s"}, total {money(c.total_value)}, average {money(c.avg_value)}
              </li>
            ))}
          </ul>
        </Block>
      )}

      {!!p.market_trends?.length && (
        <Block title="Market trends">
          <ul className="space-y-1.5">
            {p.market_trends.map((m, i) => (
              <li key={i} className="text-ink80">
                <span className="text-ink95">{m.trend}</span> <span className="text-ink60">({m.direction})</span>
                <div className="text-xs text-ink60">Evidence: {m.evidence}</div>
              </li>
            ))}
          </ul>
        </Block>
      )}
    </div>
  )
}
