"use client"

import { ErrorNote, Loading, Panel, Pill } from "@/components/kit"
import { api } from "@/lib/api"
import { hrefFor } from "@/lib/router"
import type { Onboarding, OnboardingItem } from "@/lib/tenant-types"
import { useQuery } from "@/lib/use-api"

// The setup checklist. The server decides what is done; this only shows it in words, with a link to where
// each missing piece is fixed. Items without a safe in-app address are shown without a link.

/** Only in-app hash routes are linked: a value from the server is never put into an href unchecked. */
export function safeWhere(where: string | null | undefined): string | null {
  return typeof where === "string" && /^#\/[A-Za-z0-9/_\-?=&%.]*$/.test(where) ? where : null
}

function Item({ item }: { item: OnboardingItem }) {
  const href = safeWhere(item.where)
  return (
    <li className="flex items-start gap-3 py-2">
      <Pill tone={item.done ? "ok" : item.required ? "warn" : "muted"} className="mt-0.5 shrink-0">
        {item.done ? "Done" : "Not yet"}
      </Pill>
      <div className="min-w-0 flex-1">
        <div className="text-[13px] font-medium text-ink95">
          {item.label}
          {!item.required && <span className="ml-2 text-xs font-normal text-ink50">optional</span>}
        </div>
        <p className="text-xs text-ink60">{item.detail}</p>
      </div>
      {href && !item.done && (
        <a href={href} className="shrink-0 text-[13px] text-accent hover:underline">
          Go there
        </a>
      )}
      {href && item.done && (
        <a href={href} className="shrink-0 text-xs text-ink50 hover:underline">
          Review
        </a>
      )}
    </li>
  )
}

export function OnboardingList({ data }: { data: Onboarding }) {
  const missing = data.items.filter((i) => i.required && !i.done).length
  return (
    <>
      <p className="mb-1 text-[13px] text-ink70" role="status">
        {data.ready_to_bid
          ? "Everything required is in place: this business is ready to bid."
          : `${missing} required ${missing === 1 ? "step is" : "steps are"} not done yet, so this business is not ready to bid.`}
      </p>
      <ul className="divide-y divide-ink15">
        {data.items.map((i) => (
          <Item key={i.key} item={i} />
        ))}
      </ul>
    </>
  )
}

/** On the Overview: shown only while a required step is not done (or while it cannot be read, which is said). */
export function OnboardingCard() {
  const q = useQuery(() => api.get<Onboarding>("/tenant/onboarding"), [], { pollMs: 60_000 })
  if (q.loading) return <Loading label="Checking setup" />
  if (q.error && !q.data) return <ErrorNote error={`Could not read the setup checklist: ${q.error.message}`} onRetry={() => void q.reload()} />
  if (!q.data || q.data.ready_to_bid || q.data.items.every((i) => !i.required || i.done)) return null
  return (
    <Panel
      tone="accent"
      title="Finish setting up this business"
      aside={
        <a className="text-accent hover:underline" href={hrefFor("settings", [], { tab: "setup" })}>
          Open setup
        </a>
      }
    >
      <OnboardingList data={q.data} />
    </Panel>
  )
}
