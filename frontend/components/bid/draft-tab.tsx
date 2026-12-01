"use client"

import { useCallback, useRef, useState } from "react"
import { ApprovalCard } from "@/components/approval-card"
import { EmptyState, ErrorNote, Loading, Note, Panel, Pill } from "@/components/kit"
import { Button } from "@/components/ui/button"
import { PricePanel } from "@/components/bid/shared-draft-price"
import { SECTION_STATUS, SectionPanel } from "@/components/bid/shared-draft-section"
import { api } from "@/lib/api"
import { words } from "@/lib/format"
import { useSystem } from "@/lib/system"
import { useQuery } from "@/lib/use-api"
import { cn } from "@/lib/utils"
import type { Readiness, Section } from "@/lib/types"
import { useRole, VIEWER_REASON } from "@/lib/session"

const NEW = "\u0000new"

/** The server appends the offending sentence in quotes; when there is none it is an empty pair, which says nothing. */
const tidy = (detail: string) => detail.replace(/\s*[—-]\s*“”\s*$/, "")

export function DraftTab({ bidId }: { bidId: string }) {
  const sys = useSystem()
  const readiness = useQuery(() => api.get<Readiness>(`/bids/${bidId}/readiness`), [bidId])
  const sections = useQuery(() => api.get<{ sections: Section[] }>(`/bids/${bidId}/sections`), [bidId])
  const [picked, setPicked] = useState<string | null>(null)
  const { canWork } = useRole()
  const dirty = useRef(false)
  const panelRef = useRef<HTMLDivElement>(null)

  const list = sections.data?.sections ?? []
  const current = picked ?? list[0]?.section_number ?? null
  const section = current && current !== NEW ? (list.find((s) => s.section_number === current) ?? null) : null

  const compliance = sys.approvals.filter((a) => a.rfp_id === bidId && a.checkpoint_type === "compliance" && a.status === "pending")

  const refresh = useCallback(async () => {
    await Promise.all([sections.reload(), readiness.reload(), sys.reload()])
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sections.reload, readiness.reload, sys.reload])

  const choose = useCallback((n: string) => {
    if (dirty.current && !window.confirm("You have unsaved edits to this section. Leave without saving them?")) return
    dirty.current = false
    setPicked(n)
    requestAnimationFrame(() => panelRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" }))
  }, [])

  const setDirty = useCallback((d: boolean) => {
    dirty.current = d
  }, [])

  const anyIssues = (readiness.data?.issues.length ?? 0) > 0 || list.some((s) => s.issues.length > 0)

  return (
    <div className="space-y-4">
      {!sys.known && (
        <ErrorNote
          error={sys.error ?? "Loading what is waiting on you…"}
          onRetry={() => void sys.reload()}
        />
      )}
      {sys.known && sys.error && (
        <Note tone="warn">The list of decisions waiting on you could not be refreshed ({sys.error.message}); what is shown may be out of date.</Note>
      )}
      {compliance.map((a) => (
        <ApprovalCard key={a.id} approval={a} onDone={() => void refresh()} />
      ))}

      <Panel
        title="Is the draft ready for a person to review?"
        tone={readiness.data && !readiness.data.ready ? "warn" : undefined}
        aside={
          <Button size="sm" variant="ghost" disabled={readiness.refreshing} onClick={() => void refresh()}>
            {readiness.refreshing ? "Checking…" : "Check again"}
          </Button>
        }
      >
        {readiness.loading && <Loading label="Checking the draft" />}
        {readiness.error && <ErrorNote error={readiness.error} onRetry={() => void readiness.reload()} />}
        {readiness.data && (
          <div className="space-y-2">
            <div className="flex items-center gap-2">
              <Pill tone={readiness.data.ready ? "ok" : "warn"}>{readiness.data.ready ? "Ready" : "Not ready"}</Pill>
              <span className="text-sm text-ink80">
                {readiness.data.ready
                  ? "Nothing blocks a person from reviewing this draft. Reading it is still the reviewer's job."
                  : `${readiness.data.issues.length} thing${readiness.data.issues.length === 1 ? "" : "s"} must be fixed before a person is asked to review it.`}
              </span>
            </div>
            {readiness.data.issues.length > 0 && (
              <ul className="space-y-1.5">
                {readiness.data.issues.map((i, n) => (
                  <li key={n} className="flex flex-wrap items-baseline gap-2 text-[13px] text-ink80">
                    <Pill tone="warn">{words(i.code)}</Pill>
                    {i.section ? (
                      <button type="button" className="text-accent underline-offset-2 hover:underline" onClick={() => choose(i.section as string)}>
                        Section {i.section}
                      </button>
                    ) : (
                      <span className="text-ink60">Whole draft</span>
                    )}
                    <span>{tidy(i.detail)}</span>
                  </li>
                ))}
              </ul>
            )}
            {anyIssues && (
              <Note className="text-ink70">
                The prose is the writer&apos;s. An &quot;unsupported claim&quot; issue comes from a pattern check that looks for obvious
                statements about the company with no citation. It is a backstop, not proof: it can miss a claim and it can flag a harmless
                sentence. Reading the text is still the reviewer&apos;s job.
              </Note>
            )}
          </div>
        )}
      </Panel>

      <Panel
        title="Sections"
        aside={
          <Button size="sm" variant="outline" disabled={!canWork} title={canWork ? undefined : VIEWER_REASON} onClick={() => choose(NEW)}>
            Add a section
          </Button>
        }
      >
        {sections.loading && <Loading label="Loading the sections" />}
        {sections.error && <ErrorNote error={sections.error} onRetry={() => void sections.reload()} />}
        {sections.data && list.length === 0 && current !== NEW && (
          <EmptyState title="No section has been drafted yet">Sections appear here when the drafting step writes them, or when you add one.</EmptyState>
        )}
        {sections.data && (list.length > 0 || current === NEW) && (
          <div className="grid gap-4 lg:grid-cols-[18rem_1fr]">
            <nav aria-label="Sections of the draft">
              <ul className="space-y-1.5">
                {list.map((s) => (
                  <li key={s.section_number}>
                    <button
                      type="button"
                      aria-current={current === s.section_number ? "true" : undefined}
                      onClick={() => choose(s.section_number)}
                      className={cn(
                        "w-full rounded-md border p-2.5 text-left text-[13px] outline-none focus-visible:ring-2 focus-visible:ring-accent/50",
                        current === s.section_number ? "border-accent/50 bg-accent/10" : "border-ink15 hover:bg-ink10",
                      )}
                    >
                      <div className="font-medium text-ink90">
                        {s.section_number}. {s.title ?? "Untitled"}
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-1.5">
                        <Pill tone={SECTION_STATUS[s.status].tone}>{SECTION_STATUS[s.status].label}</Pill>
                        {s.blocking && <Pill tone="warn">Blocking</Pill>}
                        <span className="text-[11px] text-ink60">
                          {s.word_count ?? "—"} words · v{s.version}
                        </span>
                      </div>
                      {s.issues.length > 0 && (
                        <ul className="mt-1.5 space-y-0.5 text-xs text-ink70">
                          {s.issues.map((i, n) => (
                            <li key={n}>
                              <span className="font-medium">{words(i.code)}:</span> {i.detail}
                            </li>
                          ))}
                        </ul>
                      )}
                    </button>
                  </li>
                ))}
              </ul>
            </nav>
            <div ref={panelRef} className="min-w-0">
              {current === NEW ? (
                <SectionPanel
                  key="new"
                  bidId={bidId}
                  section={null}
                  existingNumbers={list.map((s) => s.section_number)}
                  onDirtyChange={setDirty}
                  onCancelNew={() => {
                    dirty.current = false
                    setPicked(list[0]?.section_number ?? null)
                  }}
                  onSaved={(n) => {
                    dirty.current = false
                    setPicked(n)
                    void refresh()
                  }}
                />
              ) : section ? (
                <SectionPanel
                  key={section.section_number}
                  bidId={bidId}
                  section={section}
                  onDirtyChange={setDirty}
                  onCancelNew={() => undefined}
                  onSaved={() => void refresh()}
                />
              ) : (
                <p className="text-sm text-ink60">Choose a section to read it.</p>
              )}
            </div>
          </div>
        )}
      </Panel>

      <PricePanel bidId={bidId} onChanged={() => void refresh()} />
    </div>
  )
}
