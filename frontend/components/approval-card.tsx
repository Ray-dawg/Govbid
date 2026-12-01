"use client"

import { useState } from "react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { Checkbox } from "@/components/ui/checkbox"
import { Label } from "@/components/ui/label"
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
import { ErrorNote, Hash, Note, Pill } from "@/components/kit"
import { api, saveBlob } from "@/lib/api"
import { ago, bytes, CHECKPOINT_TEXT, money, STAGE_LABEL, words } from "@/lib/format"
import { bidHref } from "@/lib/router"
import { useAction } from "@/lib/use-api"
import type { Approval } from "@/lib/types"

/**
 * One decision, bound to the exact version of what is being decided.
 *
 * Approving sends the artifact hash shown here. If anything the decision rests on has changed since this card
 * was drawn (a draft edited, a price changed, a fact un-verified, a different address) the server refuses and
 * the card is reloaded: you are never approving something you were not shown. Rejecting needs feedback, which
 * goes back to the bid with it.
 *
 * ``bidTitle`` is shown when the card is listed away from its bid (the queue); the bid screen omits it.
 */
export function ApprovalCard({
  approval,
  bidTitle,
  solicitation,
  onDone,
}: {
  approval: Approval
  bidTitle?: string
  solicitation?: string | null
  onDone: () => void
}) {
  const ctx = approval.context ?? {}
  const sub = ctx.submission as SubmissionContext | undefined
  const isSubmission = approval.checkpoint_type === "submission"
  const live = isSubmission && sub?.mode === "live"
  const text = CHECKPOINT_TEXT[approval.checkpoint_type] ?? { title: approval.checkpoint_type, ask: "" }

  const [reviewed, setReviewed] = useState(false)
  const [notes, setNotes] = useState("")
  const [rejecting, setRejecting] = useState(false)
  const [confirming, setConfirming] = useState(false)

  const approve = useAction(async () => {
    await api.post(`/approvals/${approval.id}/approve`, {
      artifact_hash: approval.artifact_hash,
      notes: notes.trim() || null,
    })
    toast.success(
      isSubmission && sub?.mode === "dry_run"
        ? "Approved as a rehearsal. Nothing was sent."
        : isSubmission
          ? "Approved. The bid will be sent by the worker after its last checks."
          : "Approved.",
    )
    onDone()
  })
  const reject = useAction(async () => {
    await api.post(`/approvals/${approval.id}/reject`, { notes: notes.trim() })
    toast.success("Rejected. The bid goes back with your feedback.")
    onDone()
  })

  const stale = approve.error?.status === 409

  return (
    <article className="rounded-lg border border-ink15 bg-card" aria-label={`${text.title}: ${bidTitle ?? "this bid"}`}>
      <header className="flex flex-wrap items-start justify-between gap-3 border-b border-ink15 px-4 py-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <Pill tone="accent">{text.title}</Pill>
            <span className="text-xs text-ink60">
              {STAGE_LABEL[approval.stage_from]} → {STAGE_LABEL[approval.stage_to]}
            </span>
            <span className="text-xs text-ink50">asked {ago(approval.created_at)}</span>
          </div>
          {bidTitle && (
            <a href={bidHref(approval.rfp_id)} className="mt-1.5 block truncate text-sm font-semibold text-ink95 hover:text-accent">
              {bidTitle}
              {solicitation && <span className="ml-2 font-mono text-[11px] font-normal text-ink50">{solicitation}</span>}
            </a>
          )}
          <p className="mt-0.5 text-[13px] text-ink70">{text.ask}</p>
        </div>
      </header>

      <div className="space-y-3 px-4 py-3">
        {approval.checkpoint_type === "qualification" && <QualificationBody ctx={ctx} />}
        {approval.checkpoint_type === "compliance" && <ComplianceBody ctx={ctx} bidId={approval.rfp_id} />}
        {isSubmission && sub && <SubmissionBody sub={sub} bidId={approval.rfp_id} />}
        {!["qualification", "compliance", "submission"].includes(approval.checkpoint_type) && (
          <details className="text-xs text-ink70">
            <summary className="cursor-pointer">Details</summary>
            <pre className="mt-2 overflow-auto rounded bg-ink10 p-2">{JSON.stringify(ctx, null, 2)}</pre>
          </details>
        )}

        <div className="flex items-center gap-2 text-[11px] text-ink60" title="Your decision is bound to this exact version.">
          <span>Decision is bound to version</span>
          <Hash value={approval.artifact_hash} />
          <span>— if anything it rests on changes, this approval goes stale and you are asked again.</span>
        </div>

        {stale && (
          <Note tone="warn">
            This changed while you were looking at it, so your approval was refused. The card has been refreshed
            with the current version: read it again before deciding.
          </Note>
        )}
        {approve.error && !stale && <ErrorNote error={approve.error} />}
        {reject.error && <ErrorNote error={reject.error} />}

        {rejecting ? (
          <div className="space-y-2">
            <Label htmlFor={`fb-${approval.id}`}>What needs to change? (goes back to the bid with it)</Label>
            <Textarea id={`fb-${approval.id}`} value={notes} onChange={(e) => setNotes(e.target.value)} rows={3} autoFocus />
            <div className="flex gap-2">
              <Button variant="destructive" size="sm" disabled={!notes.trim() || reject.busy} onClick={() => void reject.run()}>
                {reject.busy ? "Rejecting…" : "Reject with feedback"}
              </Button>
              <Button variant="ghost" size="sm" onClick={() => setRejecting(false)}>
                Cancel
              </Button>
            </div>
          </div>
        ) : (
          <div className="space-y-2">
            <div className="flex items-start gap-2">
              <Checkbox id={`rev-${approval.id}`} checked={reviewed} onCheckedChange={(v) => setReviewed(v === true)} />
              <Label htmlFor={`rev-${approval.id}`} className="text-[13px] font-normal leading-snug text-ink80">
                {isSubmission
                  ? "I have read the email and opened the files above."
                  : approval.checkpoint_type === "compliance"
                    ? "I have read the draft and the price."
                    : "I have read this and I am deciding for myself."}
              </Label>
            </div>
            <Textarea
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              rows={2}
              placeholder="Optional note kept with your decision"
              aria-label="Optional note"
            />
            <div className="flex gap-2">
              <Button
                size="sm"
                disabled={!reviewed || approve.busy}
                onClick={() => (live ? setConfirming(true) : void approve.run())}
              >
                {approve.busy ? "Approving…" : isSubmission && !live ? "Approve rehearsal" : "Approve"}
              </Button>
              <Button size="sm" variant="outline" onClick={() => setRejecting(true)}>
                Reject…
              </Button>
            </div>
          </div>
        )}
      </div>

      <AlertDialog open={confirming} onOpenChange={setConfirming}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Send this bid for real?</AlertDialogTitle>
            <AlertDialogDescription>
              Dry-run is off. Approving lets the worker email this exact package to{" "}
              <strong className="font-mono">{sub?.destination}</strong>
              {sub?.bid_value ? ` (bid value ${money(sub.bid_value)})` : ""}, after its own last checks. An email that is
              sent cannot be taken back.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Not yet</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                setConfirming(false)
                void approve.run()
              }}
            >
              Approve and send
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </article>
  )
}

// ---------------------------------------------------------------------------------------- bodies

interface SubmissionContext {
  mode: "dry_run" | "live"
  channel?: "email" | "manual"
  destination?: string | null
  bid_value?: number | null
  unattended?: boolean
  package_sha256?: string
  reasons?: string[]
  email?: { subject: string; body: string }
  files?: { name: string; role: string; bytes: number; pages?: number; sha256: string }[]
}

function QualificationBody({ ctx }: { ctx: Record<string, any> }) {
  const q = ctx.QualificationAgent as
    | { go_decision?: boolean; score?: number; rationale?: string; risk_flags?: string[]; needs_input?: string[] }
    | undefined
  if (!q) return <Note>No recommendation was recorded. Decide from the tender itself.</Note>
  return (
    <div className="space-y-2 text-[13px]">
      <div className="flex flex-wrap items-center gap-2">
        <Pill tone={q.go_decision ? "ok" : "warn"}>{q.go_decision ? "Model suggests: go" : "Model suggests: no-go"}</Pill>
        {typeof q.score === "number" && <Pill>score {q.score}/100</Pill>}
        <span className="text-ink60">A recommendation only. You decide.</span>
      </div>
      {q.rationale && <p className="whitespace-pre-wrap text-ink80">{q.rationale}</p>}
      {!!q.risk_flags?.length && (
        <ul className="list-disc pl-5 text-ink70">
          {q.risk_flags.map((f, i) => (
            <li key={i}>{f}</li>
          ))}
        </ul>
      )}
      {!!q.needs_input?.length && <Note tone="accent">Missing facts: {q.needs_input.join("; ")}</Note>}
    </div>
  )
}

function ComplianceBody({ ctx, bidId }: { ctx: Record<string, any>; bidId: string }) {
  const c = ctx.ComplianceAgent as
    | { mandatory_met?: number; mandatory_total?: number; summary?: string; findings?: { requirement_id: string; status: string; notes?: string }[]; needs_input?: string[] }
    | undefined
  return (
    <div className="space-y-2 text-[13px]">
      {c ? (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <Pill tone={c.mandatory_met === c.mandatory_total ? "ok" : "warn"}>
              {c.mandatory_met}/{c.mandatory_total} mandatory requirements met
            </Pill>
            <span className="text-ink60">The model's own check. You are the reviewer.</span>
          </div>
          {c.summary && <p className="whitespace-pre-wrap text-ink80">{c.summary}</p>}
          {!!c.findings?.filter((f) => f.status !== "met").length && (
            <ul className="space-y-1 text-ink70">
              {c.findings
                .filter((f) => f.status !== "met")
                .map((f) => (
                  <li key={f.requirement_id}>
                    <Pill tone="warn">{words(f.status)}</Pill> {f.notes}
                  </li>
                ))}
            </ul>
          )}
        </>
      ) : (
        <Note>No automated check was recorded.</Note>
      )}
      <a className="text-accent hover:underline" href={bidHref(bidId, "draft")}>
        Open the draft and price →
      </a>
    </div>
  )
}

function SubmissionBody({ sub, bidId }: { sub: SubmissionContext; bidId: string }) {
  const download = useAction(async (name: string) => {
    const { blob, filename } = await api.blob(`/bids/${bidId}/package/files/${encodeURIComponent(name)}`)
    saveBlob(blob, filename ?? name)
  })
  return (
    <div className="space-y-3 text-[13px]">
      {sub.mode === "dry_run" ? (
        <Note tone="accent">
          <strong>Dry-run is on.</strong> Approving this records a rehearsal of exactly the email below. Nothing is sent, and a
          real send later needs a new approval.
        </Note>
      ) : (
        <Note tone="warn">
          <strong>Dry-run is off.</strong> Approving lets the worker really email this package.
        </Note>
      )}
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
        <dt className="text-ink60">Channel</dt>
        <dd className="text-ink90">{sub.channel === "manual" ? "Hand-off: a person submits it themselves" : "Email to the address the tender names"}</dd>
        {sub.destination && (
          <>
            <dt className="text-ink60">To</dt>
            <dd className="font-mono text-xs text-ink90">{sub.destination}</dd>
          </>
        )}
        <dt className="text-ink60">Bid value</dt>
        <dd className="text-ink90">{money(sub.bid_value)}</dd>
        {sub.unattended && (
          <>
            <dt className="text-ink60">Release</dt>
            <dd className="text-ink90">Eligible for unattended release under the owner's limits</dd>
          </>
        )}
      </dl>
      {!!sub.reasons?.length && (
        <ul className="list-disc pl-5 text-xs text-ink60">
          {sub.reasons.map((r, i) => (
            <li key={i}>{r}</li>
          ))}
        </ul>
      )}
      {sub.files && (
        <div>
          <div className="mb-1 text-ink60">Files in the package</div>
          <ul className="divide-y divide-ink15 rounded-md border border-ink15">
            {sub.files.map((f) => (
              <li key={f.name} className="flex items-center justify-between gap-3 px-3 py-1.5">
                <span className="truncate">
                  <span className="font-mono text-xs text-ink90">{f.name}</span>
                  <span className="ml-2 text-xs text-ink50">
                    {words(f.role)} · {bytes(f.bytes)}
                    {f.pages ? ` · ${f.pages} page${f.pages === 1 ? "" : "s"}` : ""}
                  </span>
                </span>
                <Button size="sm" variant="outline" disabled={download.busy} onClick={() => void download.run(f.name)}>
                  Open
                </Button>
              </li>
            ))}
          </ul>
          {download.error && <ErrorNote className="mt-2" error={download.error} />}
        </div>
      )}
      {sub.email && (
        <div>
          <div className="mb-1 text-ink60">The email, exactly as it would go</div>
          <div className="rounded-md border border-ink15 bg-ink10 p-3">
            <div className="mb-2 text-xs text-ink60">
              Subject: <span className="text-ink90">{sub.email.subject}</span>
            </div>
            <pre className="whitespace-pre-wrap font-sans text-[13px] text-ink90">{sub.email.body}</pre>
          </div>
        </div>
      )}
    </div>
  )
}
