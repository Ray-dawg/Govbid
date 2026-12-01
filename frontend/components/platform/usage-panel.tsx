"use client"

import { useState } from "react"
import { EmptyState, ErrorNote, Note, PageHeader, Pill } from "@/components/kit"
import { Label } from "@/components/ui/label"
import { fmtDateTime } from "@/lib/format"
import { platformApi } from "@/lib/platform-api"
import { usePlatformQuery } from "./hooks"
import { Await, SelectField, TableWrap, Td, Th, fmtInt, fmtUsd, useTenants } from "./ui"

const WINDOWS = [
  { days: 1, label: "Last 24 hours" },
  { days: 7, label: "Last 7 days" },
  { days: 30, label: "Last 30 days" },
]

/** Model usage per business. Counts and amounts only: never what was said. */
export function UsagePanel() {
  const [days, setDays] = useState(1)
  const usage = usePlatformQuery(() => platformApi.usage(days), [days])
  const tenants = useTenants()

  return (
    <div className="space-y-4">
      <PageHeader
        title="Usage"
        subtitle="Model calls, tokens and cost per business. Counts only; no content is shown."
        actions={
          <div className="flex items-center gap-2">
            <Label htmlFor="usage-window" className="text-xs text-ink60">
              Period
            </Label>
            <SelectField id="usage-window" value={days} onChange={(e) => setDays(Number(e.target.value))}>
              {WINDOWS.map((w) => (
                <option key={w.days} value={w.days}>
                  {w.label}
                </option>
              ))}
            </SelectField>
          </div>
        }
      />
      {tenants.error && <ErrorNote error={`Business names could not be loaded, so ids are shown instead. ${tenants.error.message}`} />}
      <Await query={usage} label="Loading usage">
        {({ since, usage: rows }) => (
          <>
            <p className="text-[13px] text-ink60">Since {fmtDateTime(since)}.</p>
            {rows.length === 0 ? (
              <EmptyState title="No model usage in this period" />
            ) : (
              <TableWrap caption="Model usage per business">
                <thead className="border-b border-ink15 bg-ink05">
                  <tr>
                    <Th>Business</Th>
                    <Th right>Calls</Th>
                    <Th right>Input tokens</Th>
                    <Th right>Output tokens</Th>
                    <Th right>Cost (USD)</Th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-ink15">
                  {rows.map((r) => (
                    <tr key={r.tenant_id}>
                      <Td>{tenants.nameOf(r.tenant_id)}</Td>
                      <Td right>{fmtInt(r.calls)}</Td>
                      <Td right>{fmtInt(r.input_tokens)}</Td>
                      <Td right>{fmtInt(r.output_tokens)}</Td>
                      <Td right>
                        {r.unpriced ? (
                          <span className="inline-flex flex-col items-end gap-0.5">
                            <Pill tone="accent" title="Some calls used a model with no known price, so the cost cannot be stated.">
                              price unknown
                            </Pill>
                            {r.cost_usd !== null && Number(r.cost_usd) > 0 && (
                              <span className="text-[11px] text-ink60">priced part: {fmtUsd(r.cost_usd)}</span>
                            )}
                          </span>
                        ) : (
                          fmtUsd(r.cost_usd)
                        )}
                      </Td>
                    </tr>
                  ))}
                </tbody>
              </TableWrap>
            )}
            <Note tone="muted">
              &ldquo;Price unknown&rdquo; means some calls used a model whose price is not in the price table, so no total is claimed for that business.
            </Note>
          </>
        )}
      </Await>
    </div>
  )
}
