"use client"

import { useState } from "react"
import { toast } from "sonner"
import { announceBidChanged, SelectField } from "@/components/bid/shared-bid"
import { EmptyState, ErrorNote, Loading, Note, Panel, Pill } from "@/components/kit"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label as FieldLabel } from "@/components/ui/label"
import { api, saveBlob } from "@/lib/api"
import { bytes, fmtDateTime, LABEL_TEXT, TONE } from "@/lib/format"
import { useSystem } from "@/lib/system"
import { useAction, useQuery } from "@/lib/use-api"
import type { Label, TenderDocument } from "@/lib/types"
import { useRole, VIEWER_REASON } from "@/lib/session"

const STATUS: Record<string, { text: string; tone: keyof typeof TONE; meaning: string }> = {
  parsed: { text: "Read", tone: "ok", meaning: "The file was stored and its text was read." },
  blocked: { text: "Blocked", tone: "warn", meaning: "The system did not download this. A person must supply it (see below)." },
  failed: { text: "Unreadable", tone: "warn", meaning: "The file was fetched or supplied but could not be read." },
  unsupported: { text: "Unsupported", tone: "warn", meaning: "This kind of file cannot be read by the system." },
  pending: { text: "Not yet read", tone: "muted", meaning: "Waiting to be downloaded and read." },
  external: { text: "External link", tone: "muted", meaning: "A link to another site, not a document the system holds." },
}

const ORIGIN: Record<string, string> = {
  feed: "Listed by the tender notice",
  archive: "Inside an archive",
  upload: "Uploaded by a person",
}

interface UploadResult {
  document_id: string
  preparation: string
  label: Label | null
  eligible: boolean
}

export function DocumentsTab({ bidId }: { bidId: string }) {
  const system = useSystem()
  const q = useQuery(() => api.get<{ documents: TenderDocument[]; count: number }>(`/bids/${encodeURIComponent(bidId)}/documents`), [bidId])

  if (q.loading) return <Loading label="Loading documents" />
  if (q.error && !q.data) return <ErrorNote error={q.error} onRetry={() => void q.reload()} />
  const docs = q.data!.documents
  const byId = new Map(docs.map((d) => [d.id, d]))
  const counts = {
    read: docs.filter((d) => d.status === "parsed").length,
    blocked: docs.filter((d) => d.status === "blocked").length,
  }
  // a listed document that is not read and not yet stood in for by an upload can be replaced
  const replaceable = docs.filter((d) => d.origin === "feed" && d.status !== "parsed" && !d.resolved_by)

  return (
    <div className="space-y-4">
      {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} />}

      <Panel
        title={`Documents (${docs.length})`}
        aside={
          <span>
            {counts.read} read{counts.blocked ? `, ${counts.blocked} blocked` : ""}
          </span>
        }
      >
        {docs.length === 0 ? (
          <EmptyState title="No documents recorded">
            Either this tender lists no attachments, or the system has not looked yet. Use the preparation step on the Summary
            tab to read the tender, or upload a document below.
          </EmptyState>
        ) : (
          <ul className="divide-y divide-ink15">
            {docs.map((d) => (
              <DocumentRow key={d.id} d={d} parent={d.parent_id ? byId.get(d.parent_id) : undefined} replacedBy={d.resolved_by ? byId.get(d.resolved_by) : undefined} />
            ))}
          </ul>
        )}
      </Panel>

      <UploadPanel
        bidId={bidId}
        replaceable={replaceable}
        onDone={async () => {
          announceBidChanged(bidId)
          await Promise.all([q.reload(), system.reload()])
        }}
      />
    </div>
  )
}

function DocumentRow({ d, parent, replacedBy }: { d: TenderDocument; parent?: TenderDocument; replacedBy?: TenderDocument }) {
  const st = STATUS[d.status] ?? { text: d.status, tone: "muted" as const, meaning: "" }
  const download = useAction(async () => {
    const { blob, filename } = await api.blob(`/documents/${d.id}/download`)
    saveBlob(blob, filename ?? d.name)
  })
  const facts: [string, string][] = [
    ["Type", d.detected_type ?? "—"],
    ["Size", bytes(d.size_bytes)],
    ["Pages", d.page_count != null ? String(d.page_count) : "—"],
    ["Language", d.language ?? "—"],
    ["OCR pages", String(d.ocr_pages)],
    ["Read by", d.parse_method ? d.parse_method.replace(/_/g, " ") : "—"],
  ]
  return (
    <li className="py-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="break-all text-[13px] font-medium text-ink95">{d.name}</span>
            <Pill tone={st.tone} title={st.meaning}>
              {st.text}
            </Pill>
            <Pill title="Where this document came from">{ORIGIN[d.origin] ?? d.origin}</Pill>
          </div>
          {parent && <p className="mt-0.5 text-xs text-ink50">Inside {parent.name}</p>}
        </div>
        {d.stored ? (
          <Button size="sm" variant="outline" disabled={download.busy} onClick={() => void download.run()}>
            {download.busy ? "Downloading…" : "Download"}
            <span className="sr-only"> {d.name}</span>
          </Button>
        ) : (
          <span className="text-xs text-ink50">No stored copy</span>
        )}
      </div>
      {d.reason && (
        <p className="mt-1 text-[13px] text-ink80">
          <span className="text-ink60">Why: </span>
          {d.reason}
        </p>
      )}
      {replacedBy && (
        <p className="mt-1 text-[13px] text-ink80">
          <span className="text-ink60">Resolved: </span>a person supplied <span className="break-all">{replacedBy.name}</span> in its place.
        </p>
      )}
      <dl className="mt-1.5 flex flex-wrap gap-x-5 gap-y-0.5 text-xs">
        {facts.map(([k, v]) => (
          <div key={k} className="flex gap-1">
            <dt className="text-ink50">{k}</dt>
            <dd className="text-ink80">{v}</dd>
          </div>
        ))}
        {d.fetched_at && (
          <div className="flex gap-1">
            <dt className="text-ink50">Fetched</dt>
            <dd className="text-ink80">{fmtDateTime(d.fetched_at)}</dd>
          </div>
        )}
        {d.attempts > 0 && (
          <div className="flex gap-1">
            <dt className="text-ink50">Attempts</dt>
            <dd className="text-ink80">{d.attempts}</dd>
          </div>
        )}
      </dl>
      {d.sha256 && (
        <p className="mt-1 text-[11px] text-ink50">
          SHA-256 <span className="break-all font-mono">{d.sha256}</span>
        </p>
      )}
      {download.error && <ErrorNote className="mt-2" error={download.error} />}
    </li>
  )
}

function UploadPanel({
  bidId,
  replaceable,
  onDone,
}: {
  bidId: string
  replaceable: TenderDocument[]
  onDone: () => Promise<void>
}) {
  const [file, setFile] = useState<File | null>(null)
  const [replaces, setReplaces] = useState("")
  const [inputKey, setInputKey] = useState(0)
  const { canWork } = useRole()
  const [result, setResult] = useState<UploadResult | null>(null)

  const upload = useAction(async () => {
    if (!file) return
    const form = new FormData()
    form.append("file", file)
    if (replaces) form.append("replaces", replaces)
    const r = await api.post<UploadResult>(`/bids/${encodeURIComponent(bidId)}/documents`, form)
    setResult(r)
    setFile(null)
    setReplaces("")
    setInputKey((k) => k + 1)
    toast.success("Document added and the tender was read again.")
    await onDone()
  })

  return (
    <Panel title="Supply a document yourself">
      <div className="space-y-3 text-[13px] text-ink80">
        <p>
          The sites that publish tender documents ask automated programs to stay out (their robots.txt says so), and this
          system honours that. So documents are <strong>blocked by default</strong>, and a person supplies them: download the
          document yourself from the tender notice, then upload it here. Once added, the whole tender is read and classified
          again.
        </p>
        {replaceable.length === 0 && (
          <p className="text-ink60">No listed document is waiting to be supplied. You can still add an extra or corrected document.</p>
        )}

        <form
          className="grid max-w-xl gap-3"
          onSubmit={(e) => {
            e.preventDefault()
            void upload.run()
          }}
        >
          <div className="grid gap-1">
            <FieldLabel htmlFor="doc-file" className="text-xs text-ink60">
              The file you downloaded
            </FieldLabel>
            <Input id="doc-file" key={inputKey} type="file" disabled={!canWork} onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          </div>
          <SelectField
            id="doc-replaces"
            label="Which blocked document does this replace? (optional)"
            value={replaces}
            onChange={setReplaces}
            options={[["", "None: it is an addition"], ...replaceable.map((d) => [d.id, `${d.name} (${STATUS[d.status]?.text ?? d.status})`] as [string, string])]}
          />
          <div>
            <Button type="submit" disabled={!file || upload.busy || !canWork} title={canWork ? undefined : VIEWER_REASON}>
              {upload.busy ? "Uploading and reading…" : "Upload and read it"}
            </Button>
          </div>
        </form>

        {upload.busy && <p role="status" className="text-ink60">Reading the document can take a little while.</p>}
        {upload.error && <ErrorNote error={upload.error} />}
        {result && (
          <Note tone="muted">
            Added. The tender was read again: preparation <strong>{result.preparation}</strong>; submitted by{" "}
            <strong>{result.label ? LABEL_TEXT[result.label]?.short ?? result.label : "not classified"}</strong>
            {result.eligible ? "; eligible for the automatic path." : "; not eligible for the automatic path."}
          </Note>
        )}
      </div>
    </Panel>
  )
}
