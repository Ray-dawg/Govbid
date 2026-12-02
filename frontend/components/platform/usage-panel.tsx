"use client"

import { useState } from "react"
import { EmptyState, ErrorNote, Note, PageHeader, Panel, Pill } from "@/components/kit"
import { Input } from "@/components/ui/input"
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

const DAY = /^\d{4}-\d{2}-\d{2}$/

/** The first and last day of the previous calendar month (UTC), as dates: the usual billing period. */
export function previousMonth(now: Date = new Date()): { start: string; end: string } {
  const first = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() - 1, 1))
  const next = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), 1))
  const iso = (d: Date) => d.toISOString().slice(0, 10)
  return { start: iso(first), end: iso(next) }
}

/** What is wrong with the period, in words, or null. The period is [start, end): the end day is not included. */
export function periodProblem(start: string, end: string): string | null {
  if (!DAY.test(start) || !DAY.test(end)) return "Give both days as YYYY-MM-DD."
  if (!(start < end)) return "The period must end after it starts."
  return null
}

/** Usage for billing: a fixed period, counts and sums per business, a checksum, as CSV. Nothing is invoiced here. */
function BillingReport() {
  const initial = previousMonth()
  const [start, setStart] = useState(initial.start)
  const [end, setEnd] = useState(initial.end)
  const problem = periodProblem(start, end)
  const href = problem ? undefined : `/api/platform/metering?${new URLSearchParams({ start, end, format: "csv" })}`
  return (
    <Panel title="Billing report">
      <div className="grid gap-3 sm:grid-cols-3 sm:items-end">
        <div className="grid gap-1.5">
          <Label htmlFor="bill-start">From (included)</Label>
          <Input id="bill-start" value={start} onChange={(e) => setStart(e.target.value)} placeholder="2026-03-01" />
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor="bill-end">Until (not included)</Label>
          <Input id="bill-end" value={end} onChange={(e) => setEnd(e.target.value)} placeholder="2026-04-01" />
        </div>
        {href ? (
          <a className="inline-flex h-9 items-center justify-center rounded-md border border-ink15 px-3 text-sm text-accent hover:bg-ink05" href={href} download="govbid-usage.csv">
            Download CSV
          </a>
        ) : (
          <span className="text-sm text-ink50" aria-disabled="true">Download CSV</span>
        )}
      </div>
      {problem && <ErrorNote className="mt-3" error={problem} />}
      <p className="mt-3 text-[12px] text-ink60">
        One row per business for the period (UTC): model calls, tokens, cost, what it did. A call with no known price is counted as unpriced and the row says it is
        incomplete: it is never counted as free. Usage is recorded here; nothing is invoiced.
      </p>
    </Panel>
  )
}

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
      <BillingReport />
    </div>
  )
}
