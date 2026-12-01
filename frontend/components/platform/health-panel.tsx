"use client"

import { EmptyState, ErrorNote, PageHeader, Pill } from "@/components/kit"
import { platformApi } from "@/lib/platform-api"
import { usePlatformQuery } from "./hooks"
import { Await, TableWrap, Td, Th, fmtInt, useTenants } from "./ui"

export function ChainPill({ intact }: { intact: boolean }) {
  return intact ? <Pill tone="ok">Audit chain intact</Pill> : <Pill tone="warn">AUDIT CHAIN BROKEN</Pill>
}

/** Per-business health. Counts only: never what is in a bid, a job or an escalation. */
export function HealthPanel() {
  const health = usePlatformQuery(() => platformApi.health(), [])
  const tenants = useTenants()
  return (
    <div className="space-y-4">
      <PageHeader title="Health" subtitle="Counts per business: bids, jobs, escalations, people, and whether its audit log is unbroken. Never content." />
      {tenants.error && <ErrorNote error={`Business names could not be loaded, so ids are shown instead. ${tenants.error.message}`} />}
      <Await query={health} label="Loading health">
        {({ tenants: rows }) =>
          rows.length === 0 ? (
            <EmptyState title="No businesses to report on" />
          ) : (
            <TableWrap caption="Health per business">
              <thead className="border-b border-ink15 bg-ink05">
                <tr>
                  <Th>Business</Th>
                  <Th right>Bids</Th>
                  <Th right>Queued jobs</Th>
                  <Th right>Running jobs</Th>
                  <Th right>Failed jobs</Th>
                  <Th right>Open escalations</Th>
                  <Th right>Users</Th>
                  <Th>Audit log</Th>
                </tr>
              </thead>
              <tbody className="divide-y divide-ink15">
                {[...rows]
                  .sort((a, b) => Number(a.audit_chain_intact) - Number(b.audit_chain_intact))
                  .map((r) => (
                    <tr key={r.tenant_id}>
                      <Td>{tenants.nameOf(r.tenant_id)}</Td>
                      <Td right>{fmtInt(r.bids)}</Td>
                      <Td right>{fmtInt(r.queued_jobs)}</Td>
                      <Td right>{fmtInt(r.running_jobs)}</Td>
                      <Td right>{fmtInt(r.failed_jobs)}</Td>
                      <Td right>{fmtInt(r.open_escalations)}</Td>
                      <Td right>{fmtInt(r.users)}</Td>
                      <Td>
                        <ChainPill intact={r.audit_chain_intact} />
                      </Td>
                    </tr>
                  ))}
              </tbody>
            </TableWrap>
          )
        }
      </Await>
    </div>
  )
}
