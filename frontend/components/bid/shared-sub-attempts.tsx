"use client"

import { useState } from "react"
import { toast } from "sonner"
import { EmptyState, ErrorNote, KV, Loading, Note, Panel, Pill } from "@/components/kit"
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
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { ATTEMPT_TEXT, type AttemptRow } from "@/components/bid/shared-sub-bits"
import { api } from "@/lib/api"
import { fmtDateTime, STAGE_LABEL } from "@/lib/format"
import { useAction, type QueryState } from "@/lib/use-api"
import type { Stage } from "@/lib/types"
import { useRole, VIEWER_REASON } from "@/lib/session"

interface Data {
  stage: Stage | null
  submissions: AttemptRow[]
}

const str = (v: unknown): string | null => (typeof v === "string" && v ? v : null)

function Receipt({ r }: { r: Record<string, any> }) {
  const rows: [string, string | null][] = [
    ["Note", str(r.note)],
    ["Mail server's reply", str(r.smtp_response)],
    ["Message id", str(r.message_id)],
    ["Sent to", str(r.to)],
    ["Subject", str(r.subject)],
    ["Accepted at", r.accepted_at ? fmtDateTime(String(r.accepted_at)) : null],
    ["Confirmed by", str(r.confirmed_by)],
    ["Reference the person was given", str(r.confirmation_reference)],
    ["Confirmation notes", str(r.confirmation_notes)],
    ["Confirmed at", r.confirmed_at ? fmtDateTime(String(r.confirmed_at)) : null],
  ]
  const shown = rows.filter(([, v]) => v)
  if (shown.length === 0) return null
  return (
    <div className="rounded-md border border-ink15 bg-ink10 px-3 py-1.5">
      <div className="text-xs font-medium text-ink70">Receipt</div>
      <dl>
        {shown.map(([k, v]) => (
          <KV key={k} k={k} mono={k === "Message id" || k === "Mail server's reply"}>
            {v}
          </KV>
        ))}
      </dl>
    </div>
  )
}

/** What happened when the bid went (or was rehearsed, or was handed over), and a person's way to settle an uncertain one. */
export function AttemptsPanel({ bidId, sub, onChanged }: { bidId: string; sub: QueryState<Data>; onChanged: () => void }) {
  const [dialog, setDialog] = useState<null | "confirm" | "cancel">(null)
  const { canWork } = useRole()
  const [reference, setReference] = useState("")
  const [notes, setNotes] = useState("")
  const [reason, setReason] = useState("")

  const done = async () => {
    await sub.reload()
    onChanged()
  }
  const confirm = useAction(async () => {
    await api.post(`/bids/${bidId}/submission/confirm`, { reference: reference.trim(), notes: notes.trim() || undefined })
    toast.success("Recorded: the bid was submitted. It is now in Submitted.")
    setDialog(null)
    setReference("")
    setNotes("")
    await done()
  })
  const cancel = useAction(async () => {
    await api.post(`/bids/${bidId}/submission/cancel`, { reason: reason.trim() })
    toast.success("Recorded: the bid was not submitted. It can be asked for approval again.")
    setDialog(null)
    setReason("")
    await done()
  })

  const attempts = sub.data?.submissions ?? []
  const open = (a: AttemptRow) => a.mode === "live" && (a.status === "awaiting_confirmation" || a.status === "unknown")
  const needsPerson = attempts.some(open)

  return (
    <Panel
      title="What happened"
      aside={sub.data?.stage ? <span>Bid stage: {STAGE_LABEL[sub.data.stage] ?? sub.data.stage}</span> : undefined}
    >
      <div className="space-y-3">
        {sub.loading && <Loading label="Loading the attempts" />}
        {sub.error && <ErrorNote error={sub.error} onRetry={() => void sub.reload()} />}
        {sub.data && attempts.length === 0 && (
          <EmptyState title="Nothing has been sent or rehearsed for this bid">
            An attempt appears here once a final approval has been given and the worker has acted on it.
          </EmptyState>
        )}

        {attempts.map((a) => {
          const t = ATTEMPT_TEXT[a.status]
          const cancelled = a.status === "failed" && (a.error ?? "").startsWith("cancelled by")
          return (
            <article key={a.id} className="space-y-2 rounded-md border border-ink15 p-3" aria-label={`Attempt ${fmtDateTime(a.created_at)}: ${t.label}`}>
              <div className="flex flex-wrap items-center gap-2">
                <Pill tone={t.tone}>{a.status === "sent" && a.channel === "manual" ? "Submitted by a person" : t.label}</Pill>
                <Pill tone={a.mode === "dry_run" ? "accent" : "warn"}>{a.mode === "dry_run" ? "DRY-RUN" : "LIVE"}</Pill>
                <span className="text-[13px] text-ink80">{a.channel === "email" ? "Email" : "Hand-off to a person"}</span>
              </div>
              <p className="text-[13px] text-ink80">
                {cancelled
                  ? "Cancelled by a person: the bid was not submitted."
                  : a.status === "sent" && a.channel === "manual"
                    ? "A person submitted it themselves and confirmed it here. The system sent nothing."
                    : t.meaning}
                {a.status === "sent" && a.channel !== "manual" && a.receipt?.confirmation_reference ? " A person also confirmed it was submitted." : ""}
              </p>
              <dl>
                <KV k="Destination" mono={!!a.destination}>
                  {a.destination ?? "—"}
                </KV>
                <KV k="Authorised by">{a.authorised_by}</KV>
                <KV k="Started">{fmtDateTime(a.created_at)}</KV>
                <KV k="Finished">{fmtDateTime(a.finished_at)}</KV>
                {a.resolved_by && <KV k="Settled by">{a.resolved_by}</KV>}
              </dl>
              {a.error && <ErrorNote error={a.error} />}
              {a.receipt && <Receipt r={a.receipt} />}
              {open(a) && (
                <div className="flex flex-wrap gap-2">
                  <Button size="sm" disabled={!canWork} title={canWork ? undefined : VIEWER_REASON} onClick={() => setDialog("confirm")}>
                    {a.status === "unknown" ? "It did arrive: confirm…" : "I submitted it: confirm…"}
                  </Button>
                  <Button size="sm" variant="outline" disabled={!canWork} title={canWork ? undefined : VIEWER_REASON} onClick={() => setDialog("cancel")}>
                    It was not submitted: cancel…
                  </Button>
                </div>
              )}
            </article>
          )
        })}

        {needsPerson && (
          <Note tone="accent">
            A person has to settle this. If you submitted it (or learned it arrived), confirm it with the reference you were given. If it was
            not submitted, cancel it. The system will not guess and will never retry an uncertain send by itself.
          </Note>
        )}
      </div>

      <AlertDialog
        open={dialog === "confirm"}
        onOpenChange={(o) => {
          if (!o && !confirm.busy) {
            setDialog(null)
            confirm.clear()
          }
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Confirm that this bid was submitted?</AlertDialogTitle>
            <AlertDialogDescription>
              You are stating that the bid WAS submitted (by you, by hand) or that an uncertain send did arrive. The bid moves to
              &quot;Submitted&quot; and your reference goes on the record. It does not send anything.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <div className="grid gap-3">
            <div className="grid gap-1">
              <Label htmlFor="conf-ref" className="text-xs text-ink60">
                The reference you were given (required)
              </Label>
              <Input id="conf-ref" value={reference} maxLength={500} onChange={(e) => setReference(e.target.value)} />
            </div>
            <div className="grid gap-1">
              <Label htmlFor="conf-notes" className="text-xs text-ink60">
                Notes (optional)
              </Label>
              <Textarea id="conf-notes" rows={2} maxLength={2000} value={notes} onChange={(e) => setNotes(e.target.value)} />
            </div>
          </div>
          {confirm.error && <ErrorNote error={confirm.error} />}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={confirm.busy}>Not yet</AlertDialogCancel>
            <AlertDialogAction
              disabled={!reference.trim() || confirm.busy}
              onClick={(e) => {
                e.preventDefault()
                void confirm.run()
              }}
            >
              {confirm.busy ? "Recording…" : "Yes, it was submitted"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog
        open={dialog === "cancel"}
        onOpenChange={(o) => {
          if (!o && !cancel.busy) {
            setDialog(null)
            cancel.clear()
          }
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Record that this bid was NOT submitted?</AlertDialogTitle>
            <AlertDialogDescription>
              The attempt is closed as failed and its approval is spent, which frees the bid to be asked again: reaching &quot;Ready to
              submit&quot; again needs a new approval. Do this only if you are sure it was not submitted anywhere. If a send is still
              running the server will refuse.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <div className="grid gap-1">
            <Label htmlFor="cancel-reason" className="text-xs text-ink60">
              Why (required; it goes on the record)
            </Label>
            <Textarea id="cancel-reason" rows={3} maxLength={2000} value={reason} onChange={(e) => setReason(e.target.value)} />
          </div>
          {cancel.error && <ErrorNote error={cancel.error} />}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={cancel.busy}>Keep it as it is</AlertDialogCancel>
            <AlertDialogAction
              disabled={!reason.trim() || cancel.busy}
              onClick={(e) => {
                e.preventDefault()
                void cancel.run()
              }}
            >
              {cancel.busy ? "Recording…" : "Yes, it was not submitted"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Panel>
  )
}
