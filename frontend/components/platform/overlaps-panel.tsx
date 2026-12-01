"use client"

import { EmptyState, ErrorNote, Note, PageHeader } from "@/components/kit"
import { platformApi } from "@/lib/platform-api"
import { usePlatformQuery } from "./hooks"
import { Await, TableWrap, Td, Th, useTenants } from "./ui"

/** Solicitations that more than one business has a bid on. Platform-only information. */
export function OverlapsPanel() {
  const overlaps = usePlatformQuery(() => platformApi.overlaps(), [])
  const tenants = useTenants()
  return (
    <div className="space-y-4">
      <PageHeader title="Overlaps" subtitle="Tenders that more than one business has a bid on." />
      <Note tone="accent">
        Policy: bids on a tender that more than one business is bidding on are excluded from unattended release. A person at each business releases their own. Neither business is told about the other. This list is for the platform only; do not share it with a business.
      </Note>
      {tenants.error && <ErrorNote error={`Business names could not be loaded, so ids are shown instead. ${tenants.error.message}`} />}
      <Await query={overlaps} label="Loading overlaps">
        {({ overlaps: rows }) =>
          rows.length === 0 ? (
            <EmptyState title="No overlaps">No tender currently has bids from more than one business.</EmptyState>
          ) : (
            <TableWrap caption="Solicitations with bids from more than one business">
              <thead className="border-b border-ink15 bg-ink05">
                <tr>
                  <Th>Solicitation</Th>
                  <Th>Businesses</Th>
                  <Th right>Bids</Th>
                </tr>
              </thead>
              <tbody className="divide-y divide-ink15">
                {rows.map((o) => (
                  <tr key={o.solicitation_key}>
                    <Td mono>{o.solicitation_key}</Td>
                    <Td>{o.tenant_ids.map((id) => tenants.nameOf(id)).join(", ")}</Td>
                    <Td right>{o.bids}</Td>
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
