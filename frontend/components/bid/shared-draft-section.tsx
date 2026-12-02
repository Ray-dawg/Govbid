"use client"

import { Fragment, useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { ErrorNote, Note, Pill } from "@/components/kit"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { api } from "@/lib/api"
import { fmtDate, fmtDateTime, words } from "@/lib/format"
import { hrefFor, useUnsavedGuard } from "@/lib/router"
import { useAction, useQuery } from "@/lib/use-api"
import type { KbFact, Section } from "@/lib/types"
import { useRole, VIEWER_REASON } from "@/lib/session"

type Status = Section["status"]

export const SECTION_STATUS: Record<Status, { label: string; tone: "muted" | "accent" | "ok" }> = {
  draft: { label: "Draft", tone: "muted" },
  review: { label: "In review", tone: "accent" },
  final: { label: "Final", tone: "ok" },
}

/** Same two patterns the server reads: a citation, and an explicit gap. */
const MARKERS = /(\[\[\s*fact\s*:\s*[0-9a-fA-F-]{36}\s*\]\]|\[\s*NEEDS[ _]INPUT\s*:?\s*[^\]]*\])/gi

/** Section text with citations and NEEDS INPUT gaps picked out. The marker text itself stays visible (words, not just colour). */
export function Highlighted({ text }: { text: string }) {
  const parts = text.split(MARKERS)
  return (
    <>
      {parts.map((p, i) => {
        if (i % 2 === 0) return <Fragment key={i}>{p}</Fragment>
        const gap = /^\[\s*NEEDS/i.test(p)
        return (
          <mark
            key={i}
            title={gap ? "A gap the draft cannot fill: a person must supply this" : "A citation of a verified company fact"}
            className={
              gap
                ? "rounded border border-warn/50 bg-warn/20 px-1 font-medium text-ink95"
                : "rounded border border-accent/40 bg-accent/15 px-1 font-mono text-[12px] text-ink95"
            }
          >
            {p}
          </mark>
        )
      })}
    </>
  )
}

export function MarkerHelp() {
  return (
    <Note className="text-ink70">
      <strong className="text-ink90">[NEEDS INPUT: ...]</strong> is an explicit gap: something the draft cannot say yet. While it is
      there the section is blocked and stays a draft, until a person writes it from something verified.{" "}
      <strong className="text-ink90">[[fact:&lt;id&gt;]]</strong> cites a verified company fact. When you save, the server replaces it with
      that fact&apos;s own statement, word for word; a fact that is not verified, sourced and unexpired is refused.
    </Note>
  )
}

/** Who wrote it, in words. A model's draft is labelled as the model's. */
export function authorText(agent: string | null): string {
  if (!agent) return "—"
  if (agent.includes("@")) return `${agent} (a person)`
  return `${agent} (model-written draft, not verified)`
}

function factState(f: KbFact): { usable: boolean; problems: string[] } {
  const problems: string[] = []
  if (!f.verified) problems.push("not verified")
  if (!f.active) problems.push("retired")
  if (f.expires_at && new Date(f.expires_at).getTime() <= Date.now()) problems.push(`expired ${fmtDate(f.expires_at)}`)
  return { usable: problems.length === 0, problems }
}

/** One fact a section cites, looked up as it is now in the knowledge base. */
export function CitedFact({ id }: { id: string }) {
  const q = useQuery(() => api.get<{ fact: KbFact }>(`/kb/facts/${id}`), [id])
  if (q.loading) return <li className="text-xs text-ink60">Looking up fact {id.slice(0, 8)}…</li>
  if (q.error || !q.data) {
    return (
      <li>
        <ErrorNote error={q.error ?? "Could not load this fact."} onRetry={() => void q.reload()} />
        <span className="font-mono text-[11px] text-ink50">{id}</span>
      </li>
    )
  }
  const f = q.data.fact
  const st = factState(f)
  return (
    <li className="rounded-md border border-ink15 bg-ink10 p-2.5 text-[13px]">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-ink90">{f.title}</span>
        <Pill>{words(f.kind)}</Pill>
        {st.usable ? (
          <Pill tone="ok" title={f.source ?? undefined}>
            Verified{f.verified_by ? ` by ${f.verified_by}` : ""} {f.verified_at ? fmtDate(f.verified_at) : ""}
          </Pill>
        ) : (
          <Pill tone="warn">Warning: {st.problems.join(", ")}</Pill>
        )}
        {f.expires_at && st.usable && <span className="text-xs text-ink60">expires {fmtDate(f.expires_at)}</span>}
      </div>
      <p className="mt-1 text-ink80">{f.statement}</p>
      {!st.usable && (
        <p className="mt-1 text-xs text-warn">
          This section cites a fact that can no longer be used. It will not count as ready until the fact is verified again or the
          citation is removed.
        </p>
      )}
    </li>
  )
}

interface SaveResult {
  section: string
  status: Status
  issues: { code: string; detail: string }[]
}

/**
 * One section: how it reads, what it cites, and (on request) an editor.
 *
 * The editor keeps your text on a refused save. The parent re-mounts this with a new ``key`` when the saved
 * version changes, so a successful save returns to the reading view with what the server stored.
 */
export function SectionPanel({
  bidId,
  section,
  onSaved,
  onDirtyChange,
  onCancelNew,
  existingNumbers,
}: {
  bidId: string
  /** null = adding a new section */
  section: Section | null
  onSaved: (sectionNumber: string) => void
  onDirtyChange: (dirty: boolean) => void
  onCancelNew: () => void
  /** the numbers already in use: saving a "new" section under one of them would REPLACE it */
  existingNumbers?: string[]
}) {
  const isNew = section === null
  const [editing, setEditing] = useState(isNew)
  const { canWork } = useRole()
  const [number, setNumber] = useState(section?.section_number ?? "")
  const [title, setTitle] = useState(section?.title ?? "")
  const [content, setContent] = useState(section?.content ?? "")
  const [status, setStatus] = useState<Status>(section?.status ?? "draft")
  const area = useRef<HTMLTextAreaElement>(null)
  const [pick, setPick] = useState("")

  const dirty = editing && (isNew ? content.trim() !== "" || title.trim() !== "" : title !== (section?.title ?? "") || content !== section?.content || status !== section?.status)

  useEffect(() => {
    onDirtyChange(dirty)
    return () => onDirtyChange(false)
  }, [dirty, onDirtyChange])

  useUnsavedGuard(dirty, "You have unsaved edits to this section. Leave without saving them?")

  // A newer version of this section arrived (a background drafting job, another tab) while it is open. If the
  // person is only reading, show the new text; if they are editing, keep THEIR text and say that saving replaces it.
  const [baseVersion, setBaseVersion] = useState(section?.version)
  if (section && section.version !== baseVersion && !editing) {
    setBaseVersion(section.version)
    setTitle(section.title ?? "")
    setContent(section.content)
    setStatus(section.status)
  }
  const newerExists = !!section && editing && section.version !== baseVersion

  const facts = useQuery(() => api.get<{ facts: KbFact[] }>("/kb/facts", { usable: true }), [], { enabled: editing })

  const save = useAction(async () => {
    const sn = isNew ? number.trim() : section.section_number
    const res = await api.put<SaveResult>(`/bids/${bidId}/sections/${encodeURIComponent(sn)}`, {
      title: title.trim() || undefined,
      content,
      status,
      // the version this text was written against: the server refuses the save if the section has moved on
      expected_version: isNew ? 0 : (baseVersion ?? section?.version ?? 0),
    })
    toast.success(
      res.issues.length
        ? `Saved as a draft with ${res.issues.length} open issue${res.issues.length === 1 ? "" : "s"}.`
        : `Saved section ${sn}.`,
    )
    onSaved(sn)
    return res
  })

  function insertCitation() {
    if (!pick) return
    const text = `[[fact:${pick}]]`
    const el = area.current
    const at = el ? el.selectionStart : content.length
    const end = el ? el.selectionEnd : content.length
    setContent(content.slice(0, at) + text + content.slice(end))
    requestAnimationFrame(() => {
      el?.focus()
      el?.setSelectionRange(at + text.length, at + text.length)
    })
  }

  const gaps = (content.match(/\[\s*NEEDS[ _]INPUT/gi) ?? []).length
  const cites = (content.match(/\[\[\s*fact\s*:/gi) ?? []).length
  const picked = facts.data?.facts.find((f) => f.id === pick)
  const clash = isNew && !!existingNumbers?.includes(number.trim())
  const canSave = !save.busy && content.trim() !== "" && (!isNew || number.trim() !== "") && !clash

  return (
    <div className="space-y-3">
      {!editing && section && (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold text-ink95">
              Section {section.section_number}
              {section.title ? `: ${section.title}` : ""}
            </h3>
            <Pill tone={SECTION_STATUS[section.status].tone}>{SECTION_STATUS[section.status].label}</Pill>
            {section.blocking && <Pill tone="warn">Blocking: open issues</Pill>}
            <span className="text-xs text-ink60">
              version {section.version} · {section.word_count ?? "—"} words · last written by {authorText(section.agent_id)} ·{" "}
              {fmtDateTime(section.updated_at)}
            </span>
          </div>
          <div className="whitespace-pre-wrap rounded-md border border-ink15 bg-ink10 p-3 text-[13px] leading-relaxed text-ink90">
            {section.content.trim() ? <Highlighted text={section.content} /> : <span className="text-ink50">—</span>}
          </div>
          {section.issues.length > 0 && (
            <div>
              <div className="mb-1 text-xs font-medium text-ink70">Open issues on this section</div>
              <ul className="space-y-1">
                {section.issues.map((i, n) => (
                  <li key={n} className="flex flex-wrap items-baseline gap-2 text-[13px] text-ink80">
                    <Pill tone="warn">{words(i.code)}</Pill>
                    <span>{i.detail}</span>
                    {typeof i.sentence === "string" && i.sentence && <span className="text-xs text-ink60">“{i.sentence}”</span>}
                  </li>
                ))}
              </ul>
            </div>
          )}
          <div>
            <div className="mb-1 text-xs font-medium text-ink70">
              Company facts this section cites ({section.fact_ids.length})
            </div>
            {section.fact_ids.length === 0 ? (
              <p className="text-[13px] text-ink60">None. Every statement about the company must come from a cited, verified fact.</p>
            ) : (
              <ul className="space-y-2">
                {section.fact_ids.map((id) => (
                  <CitedFact key={id} id={id} />
                ))}
              </ul>
            )}
          </div>
          <MarkerHelp />
          <Button size="sm" variant="outline" disabled={!canWork} title={canWork ? undefined : VIEWER_REASON} onClick={() => setEditing(true)}>
            Edit this section
          </Button>
        </>
      )}

      {editing && (
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault()
            if (canSave) void save.run()
          }}
        >
          <h3 className="text-sm font-semibold text-ink95">{isNew ? "New section" : `Editing section ${section.section_number}`}</h3>
          {isNew && (
            <div className="grid gap-1">
              <Label htmlFor="sec-number" className="text-xs text-ink60">
                Section number (as the tender numbers it)
              </Label>
              <Input id="sec-number" value={number} onChange={(e) => setNumber(e.target.value)} className="max-w-40" required />
            </div>
          )}
          <div className="grid gap-1">
            <Label htmlFor="sec-title" className="text-xs text-ink60">
              Title (optional; leave blank to keep the current one)
            </Label>
            <Input id="sec-title" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={500} />
          </div>
          <div className="grid gap-1">
            <Label htmlFor="sec-content" className="text-xs text-ink60">
              Text of the section
            </Label>
            <Textarea
              id="sec-content"
              ref={area}
              value={content}
              onChange={(e) => setContent(e.target.value)}
              rows={14}
              maxLength={100000}
              className="font-mono text-[13px] leading-relaxed"
            />
            <div className="text-xs text-ink60">
              {content.trim() ? content.trim().split(/\s+/).length : 0} words · {cites} citation{cites === 1 ? "" : "s"} · {gaps} NEEDS INPUT
              gap{gaps === 1 ? "" : "s"}
            </div>
          </div>

          <div className="rounded-md border border-ink15 p-2.5">
            <div className="grid gap-1">
              <Label htmlFor="sec-cite" className="text-xs text-ink60">
                Cite a verified company fact (inserts a citation where your cursor is)
              </Label>
              <div className="flex flex-wrap items-center gap-2">
                <select
                  id="sec-cite"
                  value={pick}
                  onChange={(e) => setPick(e.target.value)}
                  disabled={facts.loading}
                  className="h-9 min-w-56 max-w-full flex-1 rounded-md border border-ink15 bg-ink10 px-2 text-sm text-ink90 outline-none focus-visible:ring-2 focus-visible:ring-accent/50"
                >
                  <option value="">{facts.loading ? "Loading facts…" : "Choose a fact"}</option>
                  {(facts.data?.facts ?? []).map((f) => (
                    <option key={f.id} value={f.id}>
                      {f.title} ({words(f.kind)})
                    </option>
                  ))}
                </select>
                <Button type="button" size="sm" variant="outline" disabled={!pick} onClick={insertCitation}>
                  Insert citation
                </Button>
              </div>
              {facts.error && <ErrorNote error={facts.error} onRetry={() => void facts.reload()} />}
              {!facts.loading && !facts.error && facts.data?.facts.length === 0 && (
                <p className="text-xs text-ink60">
                  There are no verified, unexpired facts to cite. Add and verify them on the{" "}
                  <a className="text-accent hover:underline" href={hrefFor("knowledge")}>
                    Company facts page
                  </a>
                  .
                </p>
              )}
              {picked && <p className="text-xs text-ink70">Will read: “{picked.statement}”</p>}
            </div>
            {!isNew && (
              <p className="mt-2 text-xs text-ink60">
                The saved text shows each cited fact&apos;s statement in place of its citation. If you rewrite one of those sentences by
                hand it becomes ordinary prose, which the claim check may refuse: re-insert a citation instead.
              </p>
            )}
          </div>

          <div className="grid gap-1">
            <Label htmlFor="sec-status" className="text-xs text-ink60">
              Status
            </Label>
            <select
              id="sec-status"
              value={status}
              onChange={(e) => setStatus(e.target.value as Status)}
              className="h-9 max-w-48 rounded-md border border-ink15 bg-ink10 px-2 text-sm text-ink90 outline-none focus-visible:ring-2 focus-visible:ring-accent/50"
            >
              <option value="draft">Draft</option>
              <option value="review">In review</option>
              <option value="final">Final</option>
            </select>
            <p className="text-xs text-ink60">
              &quot;Final&quot; is a person&apos;s decision that this section is finished: the system never sets it for you. Saving resets
              it if the facts it cites change. A section with open issues can only be saved as a draft.
            </p>
          </div>

          <MarkerHelp />

          {clash && (
            <Note tone="warn">
              Section {number.trim()} already exists. Saving would replace it. Open that section to edit it, or choose another number.
            </Note>
          )}
          {newerExists && (
            <Note tone="warn">
              <p>
                A newer version of this section (version {section?.version}) was saved while you were editing, so saving your
                text now would be refused. Your text is kept. Choose what to do with it:
              </p>
              <div className="mt-2 flex flex-wrap gap-2">
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    if (!section) return
                    setBaseVersion(section.version)
                    setTitle(section.title ?? "")
                    setContent(section.content)
                    setStatus(section.status)
                  }}
                >
                  Take the newer text (drops mine)
                </Button>
                <Button type="button" size="sm" variant="outline" onClick={() => section && setBaseVersion(section.version)}>
                  Keep mine and replace the newer text
                </Button>
              </div>
            </Note>
          )}
          {save.error && <ErrorNote error={save.error} />}
          {save.error && <p className="text-xs text-ink60">Your text is still in the box above; nothing you typed was lost.</p>}

          <div className="flex gap-2">
            <Button type="submit" size="sm" disabled={!canSave}>
              {save.busy ? "Saving…" : "Save section"}
            </Button>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              disabled={save.busy}
              onClick={() => {
                if (dirty && !window.confirm("Discard your unsaved changes to this section?")) return
                if (isNew) onCancelNew()
                else {
                  setTitle(section.title ?? "")
                  setContent(section.content)
                  setStatus(section.status)
                  save.clear()
                  setEditing(false)
                }
              }}
            >
              {dirty ? "Discard changes" : "Close editor"}
            </Button>
          </div>
        </form>
      )}
    </div>
  )
}
