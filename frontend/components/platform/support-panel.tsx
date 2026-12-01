"use client"

import { useState } from "react"
import { EmptyState, ErrorNote, Loading, Note, PageHeader, Panel, Pill } from "@/components/kit"
import { Button } from "@/components/ui/button"
import { bytes } from "@/lib/format"
import { platformApi, type PlatformError } from "@/lib/platform-api"
import { usePlatformQuery } from "./hooks"
import { platformHref } from "./route"
import { DataTable, TableWrap, Td, Th, useTenants } from "./ui"

type Section = "bids" | "audit" | "export"

const SECTIONS: { id: Section; label: string }[] = [
  { id: "bids", label: "Bids" },
  { id: "audit", label: "The business's audit log" },
  { id: "export", label: "Export" },
]

function fetchSection(section: Section, tenantId: string): Promise<unknown> {
  if (section === "bids") return platformApi.supportBids(tenantId)
  if (section === "audit") return platformApi.supportAudit(tenantId)
  return platformApi.exportTenant(tenantId)
}

/** The list inside an answer: the answer itself, or the array under the named key. Null when there is none. */
function rowsOf(data: unknown, key: string): Record<string, unknown>[] | null {
  const list = Array.isArray(data) ? data : data && typeof data === "object" ? (data as Record<string, unknown>)[key] : undefined
  if (!Array.isArray(list)) return null
  return list.map((r) => (r && typeof r === "object" && !Array.isArray(r) ? (r as Record<string, unknown>) : { value: r }))
}

function JsonView({ data, label }: { data: unknown; label: string }) {
  const text = JSON.stringify(data, null, 2) ?? ""
  return (
    <pre aria-label={label} className="max-h-[28rem] overflow-auto rounded-lg border border-ink15 bg-ink05 p-3 font-mono text-[11px] leading-relaxed text-ink80">
      {text}
    </pre>
  )
}

function download(data: unknown, filename: string) {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" })
  const url = URL.createObjectURL(blob)
  const a = document.createElement("a")
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

/** No grant is the NORMAL state, not a fault: say what the server said, plainly, with no alarm. */
export function NoGrant({ error }: { error: PlatformError }) {
  return (
    <Note tone="muted">
      <p className="font-medium text-ink90">No access to this business&apos;s data</p>
      <p className="mt-1" data-testid="no-grant-detail">
        {error.detail}
      </p>
      <p className="mt-2 text-ink60">
        This is normal. A business&apos;s data is closed to the platform unless its owner gives a time-limited, read-only support grant. Ask the owner to give one if you need to help them.
      </p>
    </Note>
  )
}

function SupportView({ tenantId }: { tenantId: string }) {
  const tenants = useTenants()
  const [section, setSection] = useState<Section>("bids")
  const q = usePlatformQuery(() => fetchSection(section, tenantId), [tenantId, section])
  const name = tenants.data ? tenants.nameOf(tenantId) : tenantId

  return (
    <div className="space-y-4">
      <PageHeader
        title={`Support: ${name}`}
        subtitle="Read-only, and only inside a grant this business's owner has given."
        actions={
          <a className="text-xs text-accent underline-offset-2 hover:underline" href={platformHref("support")}>
            All businesses
          </a>
        }
      />
      <div role="group" aria-label="What to look at" className="flex flex-wrap gap-2">
        {SECTIONS.map((s) => (
          <Button key={s.id} size="sm" variant={section === s.id ? "default" : "outline"} aria-pressed={section === s.id} onClick={() => setSection(s.id)}>
            {s.label}
          </Button>
        ))}
      </div>

      {q.loading ? (
        <Loading label="Asking for the data" />
      ) : q.error && q.error.status === 403 ? (
        <NoGrant error={q.error} />
      ) : q.error ? (
        <ErrorNote error={q.error} onRetry={() => void q.reload()} />
      ) : q.data !== null ? (
        <>
          <Note tone="accent">
            <span role="status">
              This access was recorded in the business&apos;s audit log and in the platform&apos;s audit log. It is read-only: nothing here can change the business&apos;s data.
            </span>
          </Note>
          <SectionData section={section} data={q.data} tenantId={tenantId} />
        </>
      ) : null}
    </div>
  )
}

function SectionData({ section, data, tenantId }: { section: Section; data: unknown; tenantId: string }) {
  if (section === "export") {
    const size = JSON.stringify(data)?.length ?? 0
    return (
      <Panel
        title="Export"
        aside={
          <Button size="sm" variant="outline" onClick={() => download(data, `export-${tenantId}.json`)}>
            Download as a file
          </Button>
        }
      >
        <p className="mb-2 text-xs text-ink60">About {bytes(size)} of JSON.</p>
        <JsonView data={data} label="Export contents" />
      </Panel>
    )
  }
  const rows = rowsOf(data, section === "bids" ? "bids" : "events")
  if (rows === null) return <JsonView data={data} label={section === "bids" ? "Bids" : "Audit log"} />
  if (rows.length === 0) return <EmptyState title={section === "bids" ? "This business has no bids" : "This business's audit log is empty"} />
  return <DataTable rows={rows} caption={section === "bids" ? "The business's bids" : "The business's audit log"} />
}

function Picker() {
  const tenants = useTenants()
  return (
    <div className="space-y-4">
      <PageHeader title="Support access" subtitle="Choose a business. You see its content only if its owner has given a support grant." />
      <Note tone="muted">
        Every look at a business&apos;s data is recorded in that business&apos;s audit log and in the platform&apos;s. Without a grant you will see only that there is no access.
      </Note>
      {tenants.loading ? (
        <Loading label="Loading businesses" />
      ) : tenants.error ? (
        <ErrorNote error={tenants.error} onRetry={() => void tenants.reload()} />
      ) : (tenants.data?.tenants.length ?? 0) === 0 ? (
        <EmptyState title="No businesses yet" />
      ) : (
        <TableWrap caption="Businesses">
          <thead className="border-b border-ink15 bg-ink05">
            <tr>
              <Th>Business</Th>
              <Th>State</Th>
              <Th>Support</Th>
            </tr>
          </thead>
          <tbody className="divide-y divide-ink15">
            {tenants.data?.tenants.map((t) => (
              <tr key={t.id}>
                <Td>{t.name}</Td>
                <Td>{t.status === "suspended" ? <Pill tone="warn">Suspended</Pill> : <Pill tone="ok">Active</Pill>}</Td>
                <Td>
                  <a className="text-accent underline-offset-2 hover:underline" href={platformHref("support", t.id)} aria-label={`Open support view for ${t.name}`}>
                    Open
                  </a>
                </Td>
              </tr>
            ))}
          </tbody>
        </TableWrap>
      )}
    </div>
  )
}

export function SupportPanel({ tenantId }: { tenantId: string | null }) {
  return tenantId ? <SupportView key={tenantId} tenantId={tenantId} /> : <Picker />
}
