"use client"

import { useState } from "react"
import { EmptyState, ErrorNote, Hash, Note, PageHeader, Panel } from "@/components/kit"
import { Button } from "@/components/ui/button"
import { Label } from "@/components/ui/label"
import { fmtDateTime } from "@/lib/format"
import { platformApi, type AuditVerification } from "@/lib/platform-api"
import { usePlatformAction, usePlatformQuery } from "./hooks"
import { ChainPill } from "./health-panel"
import { Await, SelectField, TableWrap, Td, Th, useTenants } from "./ui"

const PAGE = 50

function detailText(d: unknown): string {
  if (d === null || d === undefined || d === "") return "—"
  const s = typeof d === "string" ? d : JSON.stringify(d)
  return s.length > 200 ? `${s.slice(0, 200)}…` : s
}

function Verification({ result }: { result: AuditVerification }) {
  return (
    <Panel tone={result.intact ? undefined : "warn"} title="Audit chain check">
      <div role="status" className="space-y-2">
        <ChainPill intact={result.intact} />
        {result.intact ? (
          <p className="text-[13px] text-ink70">Every entry links to the one before it. Nothing has been removed or changed.</p>
        ) : (
          <>
            <p className="text-[13px] text-ink90">The chain does not check out. Treat the log as tampered with or damaged, and investigate before relying on it.</p>
            <ul className="list-disc space-y-1 pl-5 text-[13px] text-ink90">
              {result.problems.map((p) => (
                <li key={`${p.bad_seq}-${p.reason}`}>
                  Entry {p.bad_seq}: {p.reason}
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </Panel>
  )
}

export function AuditPanel() {
  const [tenantId, setTenantId] = useState("")
  const [offset, setOffset] = useState(0)
  const tenants = useTenants()
  const page = usePlatformQuery(() => platformApi.audit({ limit: PAGE, offset, tenant_id: tenantId || undefined }), [tenantId, offset])
  const verify = usePlatformAction(() => platformApi.verifyAudit())
  const [result, setResult] = useState<AuditVerification | null>(null)

  return (
    <div className="space-y-4">
      <PageHeader
        title="Platform audit log"
        subtitle="Append-only. Every platform action, and every use of a support grant, is recorded here."
        actions={
          <Button
            variant="outline"
            disabled={verify.busy}
            onClick={async () => {
              setResult(null)
              const r = await verify.run()
              if (r) setResult(r)
            }}
          >
            {verify.busy ? "Verifying…" : "Verify audit chain"}
          </Button>
        }
      />
      {verify.error && <ErrorNote error={verify.error} />}
      {result && <Verification result={result} />}
      <div className="flex items-center gap-2">
        <Label htmlFor="audit-tenant" className="text-xs text-ink60">
          Business
        </Label>
        <SelectField
          id="audit-tenant"
          value={tenantId}
          onChange={(e) => {
            setTenantId(e.target.value)
            setOffset(0)
          }}
        >
          <option value="">All businesses and the platform</option>
          {(tenants.data?.tenants ?? []).map((t) => (
            <option key={t.id} value={t.id}>
              {t.name}
            </option>
          ))}
        </SelectField>
      </div>
      {tenants.error && <ErrorNote error={`The business filter could not be loaded. ${tenants.error.message}`} />}
      <Await query={page} label="Loading audit entries">
        {({ events }) => (
          <>
            {events.length === 0 ? (
              <EmptyState title={offset > 0 ? "No more entries" : "No audit entries match"} />
            ) : (
              <TableWrap caption="Platform audit log entries">
                <thead className="border-b border-ink15 bg-ink05">
                  <tr>
                    <Th>#</Th>
                    <Th>When</Th>
                    <Th>Event</Th>
                    <Th>Actor</Th>
                    <Th>Business</Th>
                    <Th>Subject</Th>
                    <Th>Detail</Th>
                    <Th>Hash</Th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-ink15">
                  {events.map((e) => (
                    <tr key={e.seq}>
                      <Td mono>{e.seq}</Td>
                      <Td className="whitespace-nowrap">{fmtDateTime(e.occurred_at)}</Td>
                      <Td mono>{e.event_type}</Td>
                      <Td>{e.actor ?? "—"}</Td>
                      <Td>{e.tenant_id ? tenants.nameOf(e.tenant_id) : "—"}</Td>
                      <Td className="break-words">{e.subject ?? "—"}</Td>
                      <Td className="max-w-xs break-words text-xs">{detailText(e.detail)}</Td>
                      <Td>
                        <Hash value={e.row_hash} />
                      </Td>
                    </tr>
                  ))}
                </tbody>
              </TableWrap>
            )}
            <div className="flex items-center justify-between">
              <Button variant="outline" size="sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>
                Previous page
              </Button>
              <span className="text-xs text-ink60">
                Showing {events.length === 0 ? 0 : offset + 1} to {offset + events.length}
              </span>
              <Button variant="outline" size="sm" disabled={events.length < PAGE} onClick={() => setOffset(offset + PAGE)}>
                Next page
              </Button>
            </div>
            <Note tone="muted">&ldquo;Verify audit chain&rdquo; re-computes every entry&apos;s hash from the one before it. It reads the log and changes nothing.</Note>
          </>
        )}
      </Await>
    </div>
  )
}
