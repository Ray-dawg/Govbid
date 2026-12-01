"use client"

import { useRef, useState } from "react"
import { toast } from "sonner"
import { ErrorNote, Loading, Note, Panel, Pill } from "@/components/kit"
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
import { KIND_TEXT, type Attachment, type RequiredForm } from "@/components/bid/shared-sub-bits"
import { api } from "@/lib/api"
import { bytes, fmtDateTime } from "@/lib/format"
import { useAction, useQuery } from "@/lib/use-api"
import { useRole, VIEWER_REASON } from "@/lib/session"

/** The files a person supplies (completed forms, supporting files) and the mandatory forms still owed. */
export function FilesPanel({ bidId, onChanged }: { bidId: string; onChanged: () => void }) {
  const q = useQuery(() => api.get<{ attachments: Attachment[]; required_forms: RequiredForm[] }>(`/bids/${bidId}/attachments`), [bidId])
  const atts = q.data?.attachments ?? []
  const { canWork } = useRole()
  const forms = q.data?.required_forms ?? []
  const covered = new Set(atts.filter((a) => a.active && a.requirement_id && (a.kind === "form" || a.kind === "not_applicable")).map((a) => a.requirement_id as string))

  const changed = async () => {
    await q.reload()
    onChanged()
  }

  // upload
  const fileRef = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<File | null>(null)
  const [name, setName] = useState("")
  const [kind, setKind] = useState<"form" | "supporting">("supporting")
  const [req, setReq] = useState("")
  const upload = useAction(async () => {
    if (!file) return
    const fd = new FormData()
    fd.append("file", file)
    fd.append("name", name.trim())
    fd.append("kind", kind)
    if (req) fd.append("requirement_id", req)
    await api.post(`/bids/${bidId}/attachments`, fd)
    toast.success("File added. It is part of the package the next time it is built.")
    setFile(null)
    setName("")
    setReq("")
    if (fileRef.current) fileRef.current.value = ""
    await changed()
  })

  // waive
  const [waiving, setWaiving] = useState<RequiredForm | null>(null)
  const [reason, setReason] = useState("")
  const waive = useAction(async () => {
    if (!waiving) return
    await api.post(`/bids/${bidId}/attachments/waive`, { requirement_id: waiving.id, reason: reason.trim() })
    toast.success("Recorded as not applicable, with your reason.")
    setWaiving(null)
    setReason("")
    await changed()
  })

  // deactivate
  const [removing, setRemoving] = useState<Attachment | null>(null)
  const deactivate = useAction(async () => {
    if (!removing) return
    await api.post(`/bids/${bidId}/attachments/${removing.id}/deactivate`)
    toast.success("Withdrawn. It will not be in the next package.")
    setRemoving(null)
    await changed()
  })

  const formLabel = (f: RequiredForm) => f.title || f.description || "Untitled form"

  return (
    <Panel title="Files a person supplies">
      <div className="space-y-4">
        <Note>
          The system never fills in or signs a tender form. The attestations are the company&apos;s to make: a person completes and signs each
          form and uploads it here, or states why it does not apply. Only PDF, Word (.docx), Excel (.xlsx), PNG and JPEG files are accepted,
          and the file&apos;s real contents must match its type.
        </Note>

        {q.loading && <Loading label="Loading the files" />}
        {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} />}

        {q.data && (
          <>
            <div>
              <h3 className="mb-1 text-[13px] font-semibold text-ink95">Mandatory forms the tender asks for</h3>
              {forms.length === 0 ? (
                <p className="text-[13px] text-ink60">The requirements list no mandatory form.</p>
              ) : (
                <ul className="divide-y divide-ink15 rounded-md border border-ink15">
                  {forms.map((f) => (
                    <li key={f.id} className="flex flex-wrap items-center justify-between gap-3 px-3 py-2 text-[13px]">
                      <div className="min-w-0">
                        <span className="text-ink90">{formLabel(f)}</span>
                        {f.title && f.description && <div className="text-xs text-ink60">{f.description}</div>}
                      </div>
                      <div className="flex items-center gap-2">
                        <Pill tone={covered.has(f.id) ? "ok" : "warn"}>{covered.has(f.id) ? "Covered" : "Not covered yet"}</Pill>
                        {!covered.has(f.id) && (
                          <Button size="sm" variant="outline" disabled={!canWork} title={canWork ? undefined : VIEWER_REASON} onClick={() => setWaiving(f)}>
                            Does not apply…
                          </Button>
                        )}
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div>
              <h3 className="mb-1 text-[13px] font-semibold text-ink95">Files and statements on record</h3>
              {atts.length === 0 ? (
                <p className="text-[13px] text-ink60">None yet.</p>
              ) : (
                <ul className="divide-y divide-ink15 rounded-md border border-ink15">
                  {atts.map((a) => (
                    <li key={a.id} className="flex flex-wrap items-start justify-between gap-3 px-3 py-2 text-[13px]">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-ink90">{a.name}</span>
                          <Pill>{KIND_TEXT[a.kind]}</Pill>
                          <Pill tone={a.active ? "ok" : "muted"}>{a.active ? "Active" : "Withdrawn"}</Pill>
                        </div>
                        <div className="text-xs text-ink60">
                          {a.filename ? `${a.filename} · ${bytes(a.bytes)} · ` : ""}
                          uploaded by {a.uploaded_by} · {fmtDateTime(a.created_at)}
                          {a.requirement_id && forms.find((f) => f.id === a.requirement_id) ? ` · for "${formLabel(forms.find((f) => f.id === a.requirement_id)!)}"` : ""}
                        </div>
                        {a.note && <div className="mt-0.5 text-xs text-ink70">Reason given: {a.note}</div>}
                      </div>
                      {a.active && (
                        <Button size="sm" variant="outline" disabled={!canWork} title={canWork ? undefined : VIEWER_REASON} onClick={() => setRemoving(a)}>
                          Withdraw…
                        </Button>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <form
              className="grid gap-3 rounded-md border border-ink15 p-3 md:grid-cols-2"
              onSubmit={(e) => {
                e.preventDefault()
                if (file && name.trim() && !upload.busy) void upload.run()
              }}
            >
              <h3 className="text-[13px] font-semibold text-ink95 md:col-span-2">Add a file</h3>
              <div className="grid gap-1 md:col-span-2">
                <Label htmlFor="up-file" className="text-xs text-ink60">
                  File (PDF, .docx, .xlsx, PNG or JPEG)
                </Label>
                <Input
                  id="up-file"
                  ref={fileRef}
                  type="file"
                  disabled={!canWork}
                  accept=".pdf,.docx,.xlsx,.png,.jpg,.jpeg"
                  onChange={(e) => {
                    const f = e.target.files?.[0] ?? null
                    setFile(f)
                    if (f && !name) setName(f.name.replace(/\.[^.]+$/, ""))
                  }}
                />
              </div>
              <div className="grid gap-1">
                <Label htmlFor="up-name" className="text-xs text-ink60">
                  What it is called
                </Label>
                <Input id="up-name" value={name} maxLength={200} onChange={(e) => setName(e.target.value)} />
              </div>
              <div className="grid gap-1">
                <Label htmlFor="up-kind" className="text-xs text-ink60">
                  Kind
                </Label>
                <select
                  id="up-kind"
                  value={kind}
                  onChange={(e) => setKind(e.target.value as "form" | "supporting")}
                  className="h-9 rounded-md border border-ink15 bg-ink10 px-2 text-sm text-ink90 outline-none focus-visible:ring-2 focus-visible:ring-accent/50"
                >
                  <option value="supporting">Supporting file</option>
                  <option value="form">Completed tender form (signed by a person)</option>
                </select>
              </div>
              <div className="grid gap-1 md:col-span-2">
                <Label htmlFor="up-req" className="text-xs text-ink60">
                  Which mandatory form it answers (optional; only a completed form covers one)
                </Label>
                <select
                  id="up-req"
                  value={req}
                  onChange={(e) => setReq(e.target.value)}
                  className="h-9 rounded-md border border-ink15 bg-ink10 px-2 text-sm text-ink90 outline-none focus-visible:ring-2 focus-visible:ring-accent/50"
                >
                  <option value="">None in particular</option>
                  {forms.map((f) => (
                    <option key={f.id} value={f.id}>
                      {formLabel(f)}
                    </option>
                  ))}
                </select>
              </div>
              {upload.error && <ErrorNote className="md:col-span-2" error={upload.error} />}
              <div className="md:col-span-2">
                <Button type="submit" size="sm" disabled={!file || !name.trim() || upload.busy || !canWork} title={canWork ? undefined : VIEWER_REASON}>
                  {upload.busy ? "Uploading…" : "Add the file"}
                </Button>
              </div>
            </form>
          </>
        )}
      </div>

      <AlertDialog
        open={!!waiving}
        onOpenChange={(o) => {
          if (!o && !waive.busy) {
            setWaiving(null)
            setReason("") // a reason written for one form must never be recorded against another
            waive.clear()
          }
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>State that this form does not apply?</AlertDialogTitle>
            <AlertDialogDescription>
              You are stating, under your own name, that &quot;{waiving ? formLabel(waiving) : ""}&quot; does not apply to this bid. The
              statement and your reason go on the permanent record and the package is built without that form.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <div className="grid gap-1">
            <Label htmlFor="waive-reason" className="text-xs text-ink60">
              Why it does not apply
            </Label>
            <Textarea id="waive-reason" rows={3} maxLength={2000} value={reason} onChange={(e) => setReason(e.target.value)} />
          </div>
          {waive.error && <ErrorNote error={waive.error} />}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={waive.busy}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              disabled={!reason.trim() || waive.busy}
              onClick={(e) => {
                e.preventDefault()
                void waive.run()
              }}
            >
              {waive.busy ? "Recording…" : "Record it as not applicable"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog
        open={!!removing}
        onOpenChange={(o) => {
          if (!o && !deactivate.busy) {
            setRemoving(null)
            deactivate.clear()
          }
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Withdraw this file?</AlertDialogTitle>
            <AlertDialogDescription>
              &quot;{removing?.name}&quot; will no longer be part of the package. {removing?.kind === "form" || removing?.kind === "not_applicable"
                ? "If it covers a mandatory form, that form is uncovered again and an approval that rested on it will be asked for again. "
                : ""}
              The file stays on the record; you can add it again.
            </AlertDialogDescription>
          </AlertDialogHeader>
          {deactivate.error && <ErrorNote error={deactivate.error} />}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={deactivate.busy}>Keep it</AlertDialogCancel>
            <AlertDialogAction
              disabled={deactivate.busy}
              onClick={(e) => {
                e.preventDefault()
                void deactivate.run()
              }}
            >
              {deactivate.busy ? "Withdrawing…" : "Withdraw it"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Panel>
  )
}
