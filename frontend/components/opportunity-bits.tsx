"use client"

import { Pill } from "@/components/kit"
import { closing, closingTone, LABEL_TEXT, VERDICT_TEXT, verdictTone, words } from "@/lib/format"
import type { Label, Opportunity, Verdict } from "@/lib/types"

// The small status chips every list shows. Each carries its meaning in words (and a longer explanation on
// hover), never in colour alone.

export function SubmitPill({ label, eligible }: { label: Label | null; eligible?: boolean | null }) {
  if (!label) return <Pill title="Nobody has worked out how this tender is submitted yet">Not classified</Pill>
  return (
    <Pill
      tone={label === "DIRECT" && eligible ? "ok" : label === "UNKNOWN" ? "muted" : "accent"}
      title={`${LABEL_TEXT[label].long}${label === "DIRECT" && !eligible ? ". Not eligible for the automatic path: see why in the bid." : ""}`}
    >
      {LABEL_TEXT[label].short}
      {label === "DIRECT" && !eligible ? " (blocked)" : ""}
    </Pill>
  )
}

export function VerdictPill({ verdict }: { verdict: Verdict | null }) {
  if (!verdict) return <Pill title="The hard-stop check has not run for this tender">Not checked</Pill>
  return (
    <Pill tone={verdictTone(verdict)} title={VERDICT_TEXT[verdict].long}>
      {VERDICT_TEXT[verdict].short}
    </Pill>
  )
}

export function ClosingPill({ iso, now }: { iso: string | null; now?: number }) {
  const c = closing(iso, now)
  return (
    <Pill tone={closingTone(c)} title={iso ?? undefined}>
      {c.tone === "none" ? c.text : c.tone === "closed" ? "Closed" : `Closes ${c.text}`}
    </Pill>
  )
}

export function WaitingPills({ o }: { o: Pick<Opportunity, "open_items" | "pending_approval"> }) {
  if (!o.open_items && !o.pending_approval) return null
  return (
    <>
      {o.pending_approval && <Pill tone="warn" title="A decision is waiting for you">Decision: {words(o.pending_approval)}</Pill>}
      {o.open_items > 0 && (
        <Pill tone="warn" title="The system will not continue until a person deals with this">
          {o.open_items} item{o.open_items === 1 ? "" : "s"} for you
        </Pill>
      )}
    </>
  )
}
