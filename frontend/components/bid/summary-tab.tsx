"use client"

import { useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { ApprovalCard } from "@/components/approval-card"
import { Bullets, ExternalLink, Quote, SelectField, announceBidChanged } from "@/components/bid/shared-bid"
import { JobWatch } from "@/components/bid/shared-job"
import { ErrorNote, Loading, Note, Panel, Pill } from "@/components/kit"
import { SubmitPill, VerdictPill } from "@/components/opportunity-bits"
import { EscalationCard } from "@/components/pages/queue-page"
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
import { Checkbox } from "@/components/ui/checkbox"
import { Label as FieldLabel } from "@/components/ui/label"
import { Switch } from "@/components/ui/switch"
import { Textarea } from "@/components/ui/textarea"
import { ApiError, api } from "@/lib/api"
import { ago, fmtDate, fmtDateTime, LABEL_TEXT, STAGE_LABEL, VERDICT_TEXT, words } from "@/lib/format"
import { bidHref } from "@/lib/router"
import { useRole, VIEWER_REASON } from "@/lib/session"
import { useSystem } from "@/lib/system"
import { useAction, useQuery, type QueryState } from "@/lib/use-api"
import type {
  Bid,
  ClassificationResponse,
  ClassificationRow,
  DecisionItem,
  DecisionResponse,
  Label,
  Opportunity,
  TenderDocument,
} from "@/lib/types"

type Settings = Pick<Opportunity, "autodrive" | "scope_status">

interface Core {
  bid: Bid
  /** autodrive and the scope decision, which GET /bids/{id} serves with the bid */
  opp: Settings | null
  oppError: ApiError | null
}

async function loadCore(bidId: string): Promise<Core> {
  const detail = await api.get<{ bid: Bid }>(`/bids/${encodeURIComponent(bidId)}`)
  const bid = detail.bid
  const known = typeof bid.autodrive === "boolean" && !!bid.scope_status
  return {
    bid,
    opp: known ? { autodrive: bid.autodrive as boolean, scope_status: bid.scope_status as Settings["scope_status"] } : null,
    oppError: known ? null : new ApiError(0, "The server did not say whether autodrive is on or what the scope decision is, so they are not shown."),
  }
}

export function SummaryTab({ bidId }: { bidId: string }) {
  const system = useSystem()
  const core = useQuery(() => loadCore(bidId), [bidId])
  const cls = useQuery(() => api.get<ClassificationResponse>(`/bids/${encodeURIComponent(bidId)}/classification`), [bidId])
  const dec = useQuery(() => api.get<DecisionResponse>(`/bids/${encodeURIComponent(bidId)}/decision`), [bidId])

  const changed = async () => {
    announceBidChanged(bidId)
    await Promise.all([core.reload(), cls.reload(), dec.reload(), system.reload()])
  }

  if (core.loading) return <Loading label="Loading the summary" />
  if (core.error && !core.data) return <ErrorNote error={core.error} onRetry={() => void core.reload()} />
  const { bid, opp, oppError } = core.data!

  return (
    <div className="space-y-4">
      {core.error && <ErrorNote error={core.error} onRetry={() => void core.reload()} />}
      <WaitingOnYou bidId={bidId} onChanged={changed} />
      <RunPanel bidId={bidId} stage={bid.stage} opp={opp} oppError={oppError} onChanged={changed} onRetry={() => void core.reload()} />
      <div className="grid gap-4 lg:grid-cols-2">
        <ClassificationPanel bidId={bidId} q={cls} onChanged={changed} />
        <DecisionPanel bidId={bidId} q={dec} opp={opp} oppError={oppError} onChanged={changed} />
      </div>
      <PreparationPanel bidId={bidId} onChanged={changed} />
      <TenderPanel bid={bid} />
    </div>
  )
}

// ---------------------------------------------------------------------------------- waiting on you

function WaitingOnYou({ bidId, onChanged }: { bidId: string; onChanged: () => Promise<void> }) {
  const system = useSystem()
  const mine = (id: string) => id.toLowerCase() === bidId.toLowerCase()
  const approvals = system.approvals.filter((a) => mine(a.rfp_id))
  const items = system.escalations.filter((e) => mine(e.rfp_id))

  if (system.error && !system.controls) {
    return <ErrorNote error={system.error} onRetry={() => void system.reload()} />
  }
  if (!approvals.length && !items.length) return null
  return (
    <section aria-labelledby="waiting-on-you" className="space-y-3">
      <h2 id="waiting-on-you" className="text-sm font-semibold text-ink90">
        Waiting on you <span className="font-normal text-ink60">({approvals.length + items.length})</span>
      </h2>
      <p className="text-[13px] text-ink60">The system does not continue with this bid until these are dealt with.</p>
      {approvals.map((a) => (
        <ApprovalCard key={a.id} approval={a} onDone={() => void onChanged()} />
      ))}
      {items.map((e) => (
        <EscalationCard key={e.id} item={e} onDone={() => void onChanged()} />
      ))}
    </section>
  )
}

// ----------------------------------------------------------------------------------- running the bid

function RunPanel({
  bidId,
  stage,
  opp,
  oppError,
  onChanged,
  onRetry,
}: {
  bidId: string
  stage: Bid["stage"]
  opp: Settings | null
  oppError: ApiError | null
  onChanged: () => Promise<void>
  onRetry: () => void
}) {
  const [job, setJob] = useState<{ id: string; label: string } | null>(null)
  const [confirmRun, setConfirmRun] = useState(false)
  const [confirmDrive, setConfirmDrive] = useState(false)
  const { canWork } = useRole()

  const advance = useAction(async () => {
    const r = await api.post<{ job_id: string; created: boolean }>(`/bids/${encodeURIComponent(bidId)}/advance`)
    setJob({ id: r.job_id, label: r.created ? "Next step" : "Next step (already queued)" })
    toast.success(r.created ? "The next step is queued." : "This step was already queued.")
  })
  const autodrive = useAction(async (enabled: boolean) => {
    const r = await api.put<{ autodrive: boolean; job_id: string | null }>(`/bids/${encodeURIComponent(bidId)}/autodrive`, { enabled })
    toast.success(enabled ? "Autodrive is on for this bid." : "Autodrive is off for this bid.")
    if (r.job_id) setJob({ id: r.job_id, label: "Step started by autodrive" })
    await onChanged()
  })

  if (stage === "submitted") {
    return (
      <Panel title="Running the bid">
        <p className="text-[13px] text-ink80">
          This bid has been submitted, so there is nothing left for the system to run. What happens next is on the Tracking tab.
        </p>
      </Panel>
    )
  }

  return (
    <Panel title="Running the bid">
      <div className="space-y-4 text-[13px] text-ink80">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="max-w-xl">
            Stage: <strong className="text-ink95">{STAGE_LABEL[stage]}</strong>. Running the next step makes the system do the
            work for this stage once. It stops at each approval gate and waits for a decision.
          </p>
          <Button disabled={advance.busy || !canWork} title={canWork ? undefined : VIEWER_REASON} onClick={() => setConfirmRun(true)}>
            {advance.busy ? "Queuing…" : "Run the next step…"}
          </Button>
        </div>
        {advance.error && <ErrorNote error={advance.error} />}

        <div className="border-t border-ink15 pt-3">
          {opp ? (
            <div className="flex items-start gap-3">
              <Switch
                id="autodrive"
                checked={opp.autodrive}
                disabled={autodrive.busy || !canWork}
                title={canWork ? undefined : VIEWER_REASON}
                aria-describedby="autodrive-help"
                onCheckedChange={(v) => (v ? setConfirmDrive(true) : void autodrive.run(false))}
              />
              <div>
                <FieldLabel htmlFor="autodrive" className="text-[13px] font-medium text-ink90">
                  Autodrive: {opp.autodrive ? "on" : "off"}
                </FieldLabel>
                <p id="autodrive-help" className="mt-0.5 text-ink60">
                  When on, the system keeps running steps on this bid by itself. <strong>It still stops at the go / no-go and review
                  gates.</strong> The final approval to send is also yours, unless the owner&apos;s unattended-release rule in Controls
                  lets this particular bid go by itself (off by default). It is only allowed for a tender that is classified as an
                  email bid and eligible; the server refuses otherwise.
                </p>
              </div>
            </div>
          ) : (
            oppError && <ErrorNote error={oppError} onRetry={onRetry} />
          )}
          {autodrive.error && <ErrorNote className="mt-2" error={autodrive.error} />}
        </div>

        {job && (
          <div className="border-t border-ink15 pt-3">
            <JobWatch
              key={job.id}
              jobId={job.id}
              label={job.label}
              onFinished={() => {
                void onChanged()
              }}
            />
          </div>
        )}
      </div>

      <AlertDialog open={confirmRun} onOpenChange={setConfirmRun}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Run the {STAGE_LABEL[stage]} step?</AlertDialogTitle>
            <AlertDialogDescription>
              This queues one run of this stage for a worker. It may call the language model and use tokens from the budget.
              It will stop at any approval gate. Nothing is sent to the buyer unless dry-run is off and the final approval is given by you, or by the owner&apos;s unattended-release rule if that is switched on in Controls. If the server
              refuses (a stop switch, an open item, a budget), you will see its reason.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Not now</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                setConfirmRun(false)
                void advance.run()
              }}
            >
              Run it
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={confirmDrive} onOpenChange={setConfirmDrive}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Turn autodrive on for this bid?</AlertDialogTitle>
            <AlertDialogDescription>
              The system will start running this bid&apos;s steps by itself, one after another, using the model and its budget.
              It still stops at every approval gate (go / no-go, draft review, final approval to send) and waits for you.
              You can turn it off here at any time.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep it off</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                setConfirmDrive(false)
                void autodrive.run(true)
              }}
            >
              Turn autodrive on
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Panel>
  )
}

// -------------------------------------------------------------------------------------- classification

const LABELS = Object.keys(LABEL_TEXT) as Label[]

const METHOD_TEXT: Record<string, string> = {
  rules: "Fixed rules read the tender text",
  llm: "The language model's reading",
  human: "A person stated it",
}

function yesNo(v: boolean | null | undefined, yes: string, no: string): string {
  return v === null || v === undefined ? "—" : v ? yes : no
}

function ClassificationPanel({ bidId, q, onChanged }: { bidId: string; q: QueryState<ClassificationResponse>; onChanged: () => Promise<void> }) {
  const [label, setLabel] = useState<Label | "">("")
  const [reason, setReason] = useState("")
  const [confirmCls, setConfirmCls] = useState(false)
  const { canWork } = useRole()
  const [result, setResult] = useState<{ eligible: boolean; blockers: unknown[] } | null>(null)

  const save = useAction(async () => {
    if (!label) return
    const r = await api.post<{ label: Label; autonomous_eligible: boolean; blockers: unknown[] }>(
      `/bids/${encodeURIComponent(bidId)}/classification`,
      { label, reason: reason.trim() },
    )
    setResult({ eligible: r.autonomous_eligible, blockers: r.blockers ?? [] })
    setReason("")
    toast.success("Your classification is recorded.")
    await onChanged()
  })

  if (q.loading) return <Panel title="How it is submitted"><Loading label="Loading the classification" /></Panel>
  if (q.error && !q.data) return <Panel title="How it is submitted"><ErrorNote error={q.error} onRetry={() => void q.reload()} /></Panel>
  const cur = q.data!.current
  const history = q.data!.history.slice(1)

  return (
    <Panel title="How it is submitted">
      <div className="space-y-3 text-[13px] text-ink80">
        {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} />}
        {!cur ? (
          <p>Nobody, and no rule, has worked out how this tender is submitted yet. Reading its documents (below) does that.</p>
        ) : (
          <ClassificationBody row={cur} />
        )}

        <details className="rounded-md border border-ink15 p-3">
          <summary className="cursor-pointer text-ink90">State it yourself</summary>
          <form
            className="mt-3 grid gap-3"
            onSubmit={(e) => {
              e.preventDefault()
              if (label && reason.trim().length >= 3) setConfirmCls(true)
            }}
          >
            <p className="text-ink60">
              Use this when you have read how the tender must be submitted. Your classification stands only until the tender or
              its documents change; after that it is worked out again. It can never make a tender eligible for the automatic
              path past a blocker: documents not read, a language the system cannot check, or anything else listed above still
              apply.
            </p>
            <SelectField
              id="cls-label"
              label="How the tender is submitted"
              value={label}
              onChange={(v) => setLabel(v as Label)}
              options={[["", "Choose how it is submitted…"] as [string, string], ...LABELS.map((l) => [l, `${LABEL_TEXT[l].short}: ${LABEL_TEXT[l].long}`] as [string, string])]}
            />
            <div className="grid gap-1">
              <FieldLabel htmlFor="cls-reason" className="text-xs text-ink60">
                Reason (required; kept on the record with your name)
              </FieldLabel>
              <Textarea id="cls-reason" rows={3} value={reason} maxLength={2000} onChange={(e) => setReason(e.target.value)} />
            </div>
            {save.error && <ErrorNote error={save.error} />}
            <div>
              <Button type="submit" size="sm" disabled={save.busy || !canWork || !label || reason.trim().length < 3} title={canWork ? undefined : VIEWER_REASON}>
                {save.busy ? "Saving…" : "Record my classification…"}
              </Button>
            </div>
            {result && (
              <Note tone={result.eligible ? "ok" : "muted"}>
                Recorded. {result.eligible ? "The tender is eligible for the automatic path." : "The tender is not eligible for the automatic path."}
                {result.blockers.length > 0 && (
                  <>
                    {" "}Blocked by:
                    <Bullets items={result.blockers} className="mt-1" />
                  </>
                )}
              </Note>
            )}
          </form>
        </details>
        <AlertDialog open={confirmCls} onOpenChange={setConfirmCls}>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>Record this classification?</AlertDialogTitle>
              <AlertDialogDescription>
                You are stating that this tender is submitted as: <strong>{label ? LABEL_TEXT[label].long : ""}</strong>. It is kept on
                the record with your name and is used when deciding whether the automatic path is open for this tender. It cannot
                override a blocker.
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel>Not yet</AlertDialogCancel>
              <AlertDialogAction
                onClick={() => {
                  setConfirmCls(false)
                  void save.run()
                }}
              >
                Record it
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>

        {history.length > 0 && (
          <details>
            <summary className="cursor-pointer text-ink70">Earlier classifications ({history.length})</summary>
            <ul className="mt-2 space-y-2">
              {history.map((h) => (
                <li key={h.id} className="rounded border border-ink15 p-2 text-xs">
                  <div className="flex flex-wrap items-center gap-2">
                    <Pill>{LABEL_TEXT[h.label]?.short ?? h.label}</Pill>
                    <span className="text-ink60">
                      {METHOD_TEXT[h.method] ?? h.method} · {h.decided_by} · {fmtDateTime(h.created_at)}
                    </span>
                  </div>
                  {h.rationale && <p className="mt-1 whitespace-pre-wrap text-ink70">{h.rationale}</p>}
                </li>
              ))}
            </ul>
          </details>
        )}
      </div>
    </Panel>
  )
}

function ClassificationBody({ row }: { row: ClassificationRow }) {
  const fromModel = row.method === "llm"
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <SubmitPill label={row.label} eligible={row.autonomous_eligible} />
        {fromModel && <Pill tone="accent" title="The language model's reading, not a verified fact">Model&apos;s reading</Pill>}
      </div>
      <p className="text-ink90">{LABEL_TEXT[row.label]?.long ?? row.label}</p>
      {row.rationale && <p className="whitespace-pre-wrap text-ink80">{row.rationale}</p>}
      <dl className="grid gap-x-4 gap-y-0.5 text-xs sm:grid-cols-2">
        <Fact k="Decided by" v={`${METHOD_TEXT[row.method] ?? row.method}${row.decided_by ? ` (${row.decided_by})` : ""}`} />
        <Fact k="When" v={`${fmtDateTime(row.created_at)} (${ago(row.created_at)})`} />
        <Fact k="Documents" v={yesNo(row.documents_complete, "all read", "some missing or unread")} />
        <Fact k="Language" v={row.language ?? "—"} />
        <Fact
          k="Automatic path"
          v={yesNo(row.autonomous_eligible, "eligible", "not eligible: a person must handle it")}
        />
      </dl>
      {row.blockers.length > 0 && (
        <div>
          <p className="text-xs font-medium text-ink90">Blocking the automatic path</p>
          <Bullets items={row.blockers} />
        </div>
      )}
      {row.conflicts.length > 0 && (
        <div>
          <p className="text-xs font-medium text-ink90">Conflicts the rules found</p>
          <Bullets items={row.conflicts} />
        </div>
      )}
      {row.evidence.length > 0 && (
        <div className="space-y-1.5">
          <p className="text-xs font-medium text-ink90">Evidence from the tender</p>
          {row.evidence.map((ev, i) => {
            const e = ev as {
              rule?: string
              label?: string
              emails?: string[]
              negated?: boolean
              quote?: string
              source_label?: string
              page?: number | null
              note?: string
            }
            return (
              <div key={i} className="rounded border border-ink15 p-2 text-xs text-ink70">
                <div>
                  {e.rule ? <>Rule <span className="font-mono">{e.rule}</span></> : "A statement"}
                  {e.label && <> pointed to {LABEL_TEXT[e.label as Label]?.short ?? e.label}</>}
                  {e.negated && <strong> (the wording was negated, so it was not counted)</strong>}
                  {e.note && <> · {e.note}</>}
                </div>
                {!!e.emails?.length && (
                  <div>
                    Addresses named: <span className="break-all font-mono">{e.emails.join(", ")}</span>
                  </div>
                )}
                {e.quote && (
                  <Quote source={[e.source_label, e.page != null ? `page ${e.page}` : null].filter(Boolean).join(", ") || undefined}>
                    {e.quote}
                  </Quote>
                )}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

function Fact({ k, v }: { k: string; v: string }) {
  return (
    <div className="flex gap-1.5">
      <dt className="text-ink50">{k}</dt>
      <dd className="text-ink80">{v}</dd>
    </div>
  )
}

// ------------------------------------------------------------------------------------------ decision

const SCOPE_TEXT: Record<string, string> = {
  in_scope: "In scope: goods or services we can bid on",
  out_of_scope: "Out of scope: not something we bid on",
  unknown: "Not decided yet",
}

function DecisionPanel({
  bidId,
  q,
  opp,
  oppError,
  onChanged,
}: {
  bidId: string
  q: QueryState<DecisionResponse>
  opp: Settings | null
  oppError: ApiError | null
  onChanged: () => Promise<void>
}) {
  const [scope, setScope] = useState<"in_scope" | "out_of_scope" | "">("")
  const { canWork } = useRole()
  const [reason, setReason] = useState("")

  const evaluate = useAction(async () => {
    await api.post(`/bids/${encodeURIComponent(bidId)}/decision/evaluate`)
    toast.success("The hard-stop check was run again.")
    await onChanged()
  })
  const setScopeAction = useAction(async () => {
    if (!scope) return
    const r = await api.post<{ verdict: string }>(`/bids/${encodeURIComponent(bidId)}/scope`, { scope, reason: reason.trim() })
    setReason("")
    toast.success(`Scope recorded. The check now says: ${VERDICT_TEXT[r.verdict as keyof typeof VERDICT_TEXT]?.short ?? words(r.verdict)}.`)
    await onChanged()
  })

  if (q.loading) return <Panel title="Hard-stop check"><Loading label="Loading the check" /></Panel>
  if (q.error && !q.data) return <Panel title="Hard-stop check"><ErrorNote error={q.error} onRetry={() => void q.reload()} /></Panel>
  const cur = q.data!.current

  return (
    <Panel
      title="Hard-stop check"
      aside={
        <Button size="sm" variant="outline" disabled={evaluate.busy || !canWork} title={canWork ? undefined : VIEWER_REASON} onClick={() => void evaluate.run()}>
          {evaluate.busy ? "Checking…" : "Run the check again"}
        </Button>
      }
    >
      <div className="space-y-3 text-[13px] text-ink80">
        {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} />}
        {evaluate.error && <ErrorNote error={evaluate.error} />}
        <p className="text-ink60">
          A hard stop is a rule the tender itself triggers (for example, the wrong kind of procurement). <strong>It cannot be
          overridden from here</strong>: no setting, scope choice or classification on this screen turns a No bid into a bid.
          Only a change in the tender, or settling the fact the stop rests on, changes the answer. The check is free and uses
          no model.
        </p>

        {!cur ? (
          <p>The check has not been run for this tender. Run it above.</p>
        ) : (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <VerdictPill verdict={cur.verdict} />
              <span className="text-ink60">
                {VERDICT_TEXT[cur.verdict]?.long} · checked {ago(cur.created_at)} by {cur.decided_by}
              </span>
            </div>
            {cur.stops.length > 0 && <ItemList title="Hard stops" tone="warn" items={cur.stops} />}
            {cur.needs_input.length > 0 && <ItemList title="Needs a person" tone="accent" items={cur.needs_input} />}
            {cur.stops.length === 0 && cur.needs_input.length === 0 && (
              <p className="text-ink60">No stop applies and nothing is missing.</p>
            )}
            <details className="text-xs text-ink60">
              <summary className="cursor-pointer">What the check looked at</summary>
              <pre className="mt-1 max-h-60 overflow-auto rounded bg-ink10 p-2 text-[11px] text-ink70" tabIndex={0}>
                {JSON.stringify(cur.facts, null, 2)}
              </pre>
              <p className="mt-1">Rules version {cur.rules_version}.</p>
            </details>
          </div>
        )}

        <div className="border-t border-ink15 pt-3">
          <h3 className="text-xs font-semibold text-ink90">Goods or services (scope)</h3>
          {opp ? (
            <p className="mt-0.5">
              Current: <strong>{SCOPE_TEXT[opp.scope_status] ?? opp.scope_status}</strong>.
            </p>
          ) : (
            oppError && <p className="mt-0.5 text-ink60">The current scope could not be read ({oppError.message})</p>
          )}
          <form
            className="mt-2 grid gap-3"
            onSubmit={(e) => {
              e.preventDefault()
              void setScopeAction.run()
            }}
          >
            <p className="text-ink60">
              The notice&apos;s own categories are only a first guess. If you have read the tender and know whether it is in
              scope, say so. The check is run again straight away.
            </p>
            <SelectField
              id="scope"
              label="Scope"
              value={scope}
              onChange={(v) => setScope(v as "in_scope" | "out_of_scope" | "")}
              options={[
                ["", "Choose…"],
                ["in_scope", SCOPE_TEXT.in_scope],
                ["out_of_scope", SCOPE_TEXT.out_of_scope],
              ]}
            />
            <div className="grid gap-1">
              <FieldLabel htmlFor="scope-reason" className="text-xs text-ink60">
                Reason (required; kept on the record with your name)
              </FieldLabel>
              <Textarea id="scope-reason" rows={2} value={reason} maxLength={1000} onChange={(e) => setReason(e.target.value)} />
            </div>
            {setScopeAction.error && <ErrorNote error={setScopeAction.error} />}
            <div>
              <Button type="submit" size="sm" variant="outline" disabled={setScopeAction.busy || !canWork || !scope || reason.trim().length < 3} title={canWork ? undefined : VIEWER_REASON}>
                {setScopeAction.busy ? "Saving…" : "Record scope"}
              </Button>
            </div>
          </form>
        </div>
      </div>
    </Panel>
  )
}

function ItemList({ title, tone, items }: { title: string; tone: "warn" | "accent"; items: DecisionItem[] }) {
  return (
    <div>
      <h3 className="text-xs font-semibold text-ink90">
        {title} ({items.length})
      </h3>
      <ul className="mt-1 space-y-2">
        {items.map((it, i) => (
          <li key={`${it.code}-${i}`} className={tone === "warn" ? "rounded border border-warn/30 bg-warn/5 p-2" : "rounded border border-accent/30 bg-accent/5 p-2"}>
            <div className="font-mono text-[11px] text-ink60">{it.code}</div>
            <p className="text-ink90">{it.detail}</p>
            {it.quote && <Quote source={it.source ? `From the tender: ${it.source}` : "From the tender"}>{it.quote}</Quote>}
            {!it.quote && it.source && <p className="text-xs text-ink50">Source: {it.source}</p>}
          </li>
        ))}
      </ul>
    </div>
  )
}

// ------------------------------------------------------------------------------------- preparation

interface PreparationRow {
  status: "pending" | "running" | "done" | "failed"
  documents_total: number
  documents_parsed: number
  documents_complete: boolean
  documents_note: string | null
  language: string | null
  attempts: number
  last_error: string | null
  started_at: string | null
  finished_at: string | null
  updated_at: string
}

const PREP_TEXT: Record<string, string> = {
  pending: "Not started",
  running: "Running now",
  done: "Finished",
  failed: "Failed",
}

function PreparationPanel({ bidId, onChanged }: { bidId: string; onChanged: () => Promise<void> }) {
  const [fast, setFast] = useState(false)
  const [force, setForce] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const { canWork } = useRole()
  const sawRunning = useRef(false)
  const startedAt = useRef(0)
  const [stalled, setStalled] = useState(false)

  const q = useQuery(
    () => api.get<{ preparation: PreparationRow | null }>(`/bids/${encodeURIComponent(bidId)}/preparation`),
    [bidId],
    { pollMs: fast ? 3000 : undefined },
  )
  const docs = useQuery(() => api.get<{ documents: TenderDocument[] }>(`/bids/${encodeURIComponent(bidId)}/documents`), [bidId])

  const prep = q.data?.preparation ?? null
  useEffect(() => {
    if (!q.data) return
    const status = q.data.preparation?.status
    if (status === "running") {
      sawRunning.current = true
      const began = q.data.preparation?.started_at ? Date.parse(q.data.preparation.started_at) : NaN
      // a run that has said "running" for over 30 minutes has stalled: stop polling it so the button can be used
      const gone = Number.isFinite(began) && Date.now() - began > 30 * 60_000
      setStalled(gone)
      setFast(!gone)
      return
    }
    setStalled(false)
    if (!fast) return
    // stop asking once it has been seen to finish, or when it never showed as running within 20 s of the request
    if (sawRunning.current || Date.now() - startedAt.current > 20_000) {
      setFast(false)
      sawRunning.current = false
      void docs.reload()
      void onChanged()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q.data])

  const start = useAction(async () => {
    await api.post(`/bids/${encodeURIComponent(bidId)}/prepare`, { force })
    sawRunning.current = false
    startedAt.current = Date.now()
    setFast(true)
    toast.success("Started. The tender's documents are being read.")
  })

  const blocked = (docs.data?.documents ?? []).filter((d) => d.status === "blocked" && !d.resolved_by)
  const running = (prep?.status === "running" && !stalled) || fast

  return (
    <Panel
      title="Reading the tender's documents"
      aside={
        <Button size="sm" variant="outline" disabled={start.busy || running || !canWork} title={canWork ? undefined : VIEWER_REASON} onClick={() => setConfirming(true)}>
          {start.busy ? "Starting…" : running ? "Reading…" : "Download and read again…"}
        </Button>
      }
    >
      <div className="space-y-3 text-[13px] text-ink80">
        {q.loading && <Loading label="Loading" />}
        {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} />}
        {start.error && <ErrorNote error={start.error} />}
        {q.data && !prep && <p>The documents have not been prepared yet.</p>}
        {prep && (
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <Pill tone={prep.status === "done" ? "ok" : prep.status === "failed" ? "warn" : "muted"}>{PREP_TEXT[prep.status] ?? prep.status}</Pill>
              <span>
                {prep.documents_parsed} of {prep.documents_total} document{prep.documents_total === 1 ? "" : "s"} read
              </span>
              <Pill tone={prep.documents_complete ? "ok" : "warn"}>
                {prep.documents_complete ? "Documents complete" : "Documents incomplete"}
              </Pill>
              <span className="text-ink60">updated {ago(prep.updated_at)}</span>
            </div>
            {prep.documents_note && <p className="whitespace-pre-wrap">{prep.documents_note}</p>}
            {prep.last_error && (
              <Note tone="warn">
                <span className="font-medium">The last attempt reported: </span>
                {prep.last_error}
              </Note>
            )}
            {!prep.documents_complete && (
              <p className="text-ink60">
                While documents are missing, the system cannot rule out a hard stop or an unusual way to submit, so it keeps
                the tender off the automatic path.
              </p>
            )}
          </div>
        )}

        {docs.error && <ErrorNote error={docs.error} onRetry={() => void docs.reload()} />}
        {blocked.length > 0 && (
          <Note tone="warn">
            <p className="font-medium">
              {blocked.length} document{blocked.length === 1 ? " was" : "s were"} blocked, not downloaded.
            </p>
            <p className="mt-0.5">
              The sites that publish these documents ask automated programs to stay out, and the system honours that. Download{" "}
              {blocked.length === 1 ? "it" : "them"} yourself and upload {blocked.length === 1 ? "it" : "them"} on the{" "}
              <a className="underline" href={bidHref(bidId, "documents")}>Documents tab</a>.
            </p>
            <ul className="mt-1 list-disc pl-5">
              {blocked.map((d) => (
                <li key={d.id} className="break-words">
                  <span className="font-medium">{d.name}</span>
                  {d.reason ? `: ${d.reason}` : ""}
                </li>
              ))}
            </ul>
          </Note>
        )}
      </div>

      <AlertDialog open={confirming} onOpenChange={setConfirming}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Download and read this tender&apos;s documents?</AlertDialogTitle>
            <AlertDialogDescription>
              The system will ask the publishing sites for this tender&apos;s documents, but only where each site&apos;s
              robots.txt allows it. Anything not allowed is recorded as blocked and you supply it yourself. Then every
              document is read and the tender is classified again. Nothing about you or your company is sent.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <div className="flex items-center gap-2 px-0 pb-2">
            <Checkbox id="prep-force" checked={force} onCheckedChange={(v) => setForce(v === true)} />
            <FieldLabel htmlFor="prep-force" className="text-[13px] font-normal text-ink80">
              Also read again the documents already stored
            </FieldLabel>
          </div>
          <AlertDialogFooter>
            <AlertDialogCancel>Not now</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                setConfirming(false)
                void start.run()
              }}
            >
              Start
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Panel>
  )
}

// ------------------------------------------------------------------------------------------- tender

function TenderPanel({ bid }: { bid: Bid }) {
  return (
    <Panel title="The tender">
      <div className="space-y-2 text-[13px] text-ink80">
        <dl className="grid gap-x-6 gap-y-0.5 sm:grid-cols-2">
          <Fact k="Published" v={fmtDate(bid.published_date)} />
          <Fact k="Closes" v={fmtDateTime(bid.closing_date)} />
          <Fact k="Source" v={bid.source ?? "—"} />
          <Fact k="NAICS" v={bid.naics_code ?? "—"} />
        </dl>
        <p>
          {bid.source_url ? (
            <ExternalLink href={bid.source_url}>Open the original notice</ExternalLink>
          ) : (
            <span className="text-ink60">No link to the original notice is recorded.</span>
          )}
        </p>
        {bid.description ? (
          <div
            tabIndex={0}
            aria-label="Tender description"
            className="max-h-96 overflow-auto whitespace-pre-wrap break-words rounded-md border border-ink15 bg-ink10/50 p-3 text-ink80 outline-none focus-visible:ring-2 focus-visible:ring-accent/50"
          >
            {bid.description}
          </div>
        ) : (
          <p className="text-ink60">The tender has no description recorded.</p>
        )}
      </div>
    </Panel>
  )
}
