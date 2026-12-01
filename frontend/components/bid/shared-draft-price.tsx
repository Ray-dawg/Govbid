"use client"

import { useState } from "react"
import { toast } from "sonner"
import { ErrorNote, Loading, Note, Panel, Pill } from "@/components/kit"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Table, TableBody, TableCell, TableFooter, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { api } from "@/lib/api"
import { ago, fmtDateTime, money, words } from "@/lib/format"
import { hrefFor } from "@/lib/router"
import { useAction, useQuery } from "@/lib/use-api"
import type { KbRate, Price, SectionIssue } from "@/lib/types"
import { useRole, VIEWER_REASON } from "@/lib/session"

interface Row {
  key: number
  rate_card_id: string
  quantity: string
  description: string
}

interface SetPriceResult {
  status: string
  total: number | string | null
  issues: SectionIssue[]
}

let nextKey = 1
const blank = (): Row => ({ key: nextKey++, rate_card_id: "", quantity: "", description: "" })

function qtyOk(q: string): boolean {
  const n = Number(q)
  return q.trim() !== "" && Number.isFinite(n) && n > 0 && n <= 1_000_000
}

/** The price of the bid: from the verified rate card, computed by the server, never typed. */
export function PricePanel({ bidId, onChanged }: { bidId: string; onChanged: () => void }) {
  const price = useQuery(() => api.get<{ price: Price | null }>(`/bids/${bidId}/price`), [bidId])
  const [editing, setEditing] = useState(false)
  const { canWork } = useRole()
  const [rows, setRows] = useState<Row[]>([])
  const [outcome, setOutcome] = useState<SetPriceResult | null>(null)
  // only entries the server says are usable (verified, active, unexpired); fetched when the form opens
  const rates = useQuery(() => api.get<{ rates: KbRate[] }>("/kb/rates", { usable: true }), [], { enabled: editing })

  const usable = (rates.data?.rates ?? []).filter((r) => r.usable !== false)

  const submit = useAction(async () => {
    const res = await api.post<SetPriceResult>(`/bids/${bidId}/price`, {
      lines: rows.map((r) => ({ rate_card_id: r.rate_card_id, quantity: Number(r.quantity), description: r.description.trim() })),
    })
    setOutcome(res)
    await price.reload()
    onChanged()
    if (res.status === "ready") {
      toast.success("Price set. The server computed every amount from the rate card.")
      setEditing(false)
    } else {
      toast.error("The server could not build a price from those lines. Its reasons are shown.")
    }
    return res
  })

  function open() {
    const p = price.data?.price
    setRows(p && p.lines.length ? p.lines.map((l) => ({ key: nextKey++, rate_card_id: l.rate_card_id, quantity: l.quantity, description: l.description })) : [blank()])
    setOutcome(null)
    submit.clear()
    setEditing(true)
  }

  const p = price.data?.price ?? null
  const offered = new Set(usable.map((r) => r.id))
  const hidden = rows.filter((r) => r.rate_card_id && !offered.has(r.rate_card_id))
  const valid =
    rows.length > 0 && hidden.length === 0 && rows.every((r) => r.rate_card_id && qtyOk(r.quantity) && r.description.trim())
  const update = (key: number, patch: Partial<Row>) => setRows((rs) => rs.map((r) => (r.key === key ? { ...r, ...patch } : r)))

  return (
    <Panel
      title="Price"
      aside={
        !editing && (
          <Button size="sm" variant="outline" onClick={open} disabled={price.loading || !canWork} title={canWork ? undefined : VIEWER_REASON}>
            {p ? "Change the price" : "Set the price"}
          </Button>
        )
      }
    >
      <div className="space-y-3">
        <Note>
          Every rate comes from your verified rate card; you choose the entry and the quantity and the server copies the rate and works
          out each amount. No benchmark, markup, margin or tax is added. All amounts are in Canadian dollars (CAD).
        </Note>

        {price.loading && <Loading label="Loading the price" />}
        {price.error && <ErrorNote error={price.error} onRetry={() => void price.reload()} />}

        {!price.loading && !price.error && !p && !editing && (
          <p className="text-sm text-ink70">No price has been set for this bid yet.</p>
        )}

        {p && !editing && (
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <Pill tone={p.status === "ready" ? "ok" : "warn"}>{p.status === "ready" ? "Price ready" : `No usable price: ${words(p.status)}`}</Pill>
              <span className="text-xs text-ink60">
                Set by {p.created_by} · {fmtDateTime(p.created_at)} ({ago(p.created_at)}) · version {p.seq}
              </span>
            </div>
            {p.lines.length > 0 && (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Role</TableHead>
                    <TableHead>Description</TableHead>
                    <TableHead className="text-right">Rate</TableHead>
                    <TableHead className="text-right">Quantity</TableHead>
                    <TableHead className="text-right">Amount</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {p.lines.map((l, i) => (
                    <TableRow key={`${l.rate_card_id}-${i}`}>
                      <TableCell className="text-ink90">{l.role}</TableCell>
                      <TableCell className="whitespace-normal text-ink80">{l.description}</TableCell>
                      <TableCell className="text-right tabular-nums">
                        {money(l.rate, true)} / {l.unit}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">{l.quantity}</TableCell>
                      <TableCell className="text-right tabular-nums">{money(l.extended, true)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
                <TableFooter>
                  <TableRow>
                    <TableCell colSpan={4} className="text-right font-medium">
                      Total
                    </TableCell>
                    <TableCell className="text-right font-semibold tabular-nums">
                      {p.total === null ? "—" : `${money(p.total, true)} ${p.currency}`}
                    </TableCell>
                  </TableRow>
                </TableFooter>
              </Table>
            )}
            {p.status !== "ready" && p.total === null && p.lines.length > 0 && (
              <p className="text-xs text-ink60">These are only the lines the server could price. There is no total until every line prices.</p>
            )}
            {p.issues.length > 0 && (
              <ul className="space-y-1">
                {p.issues.map((i, n) => (
                  <li key={n} className="flex flex-wrap items-baseline gap-2 text-[13px] text-ink80">
                    <Pill tone="warn">{words(i.code)}</Pill>
                    {i.detail}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}

        {editing && (
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault()
              if (valid && !submit.busy) void submit.run()
            }}
          >
            {rates.loading && <Loading label="Loading the rate card" />}
            {rates.error && <ErrorNote error={rates.error} onRetry={() => void rates.reload()} />}
            {hidden.length > 0 && !rates.loading && (
              <Note tone="warn">
                {hidden.length} line{hidden.length === 1 ? " uses" : "s use"} a rate that is no longer usable (retired, unverified or expired). Choose a
                current entry for {hidden.length === 1 ? "it" : "them"} before saving.
              </Note>
            )}
            {!rates.loading && !rates.error && usable.length === 0 && (
              <Note tone="warn">
                There are no usable rate-card entries. Only entries a person has verified, that are active and have not expired can be
                used. Add and verify one on the{" "}
                <a className="text-accent underline" href={hrefFor("knowledge")}>
                  Company facts page
                </a>
                , then come back.
              </Note>
            )}

            {usable.length > 0 && (
              <ul className="space-y-3">
                {rows.map((r, n) => (
                  <li key={r.key} className="grid gap-2 rounded-md border border-ink15 p-3 md:grid-cols-[2fr_1fr_3fr_auto] md:items-end">
                    <div className="grid gap-1">
                      <Label htmlFor={`pr-rate-${r.key}`} className="text-xs text-ink60">
                        Rate-card entry (line {n + 1})
                      </Label>
                      <select
                        id={`pr-rate-${r.key}`}
                        value={r.rate_card_id}
                        onChange={(e) => update(r.key, { rate_card_id: e.target.value })}
                        className="h-9 rounded-md border border-ink15 bg-ink10 px-2 text-sm text-ink90 outline-none focus-visible:ring-2 focus-visible:ring-accent/50"
                      >
                        <option value="">Choose an entry</option>
                        {usable.map((x) => (
                          <option key={x.id} value={x.id}>
                            {x.role}: {money(x.rate, true)} per {x.unit} (verified)
                          </option>
                        ))}
                      </select>
                    </div>
                    <div className="grid gap-1">
                      <Label htmlFor={`pr-qty-${r.key}`} className="text-xs text-ink60">
                        Quantity
                      </Label>
                      <Input
                        id={`pr-qty-${r.key}`}
                        inputMode="decimal"
                        value={r.quantity}
                        onChange={(e) => update(r.key, { quantity: e.target.value })}
                        aria-invalid={r.quantity !== "" && !qtyOk(r.quantity)}
                      />
                    </div>
                    <div className="grid gap-1">
                      <Label htmlFor={`pr-desc-${r.key}`} className="text-xs text-ink60">
                        What this line is for
                      </Label>
                      <Input
                        id={`pr-desc-${r.key}`}
                        value={r.description}
                        maxLength={300}
                        onChange={(e) => update(r.key, { description: e.target.value })}
                      />
                    </div>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      disabled={rows.length === 1}
                      onClick={() => setRows((rs) => rs.filter((x) => x.key !== r.key))}
                    >
                      Remove line {n + 1}
                    </Button>
                  </li>
                ))}
              </ul>
            )}

            {outcome && outcome.status !== "ready" && (
              <Note tone="warn">
                <div className="font-medium">The server did not produce a price ({words(outcome.status)}).</div>
                <ul className="mt-1 list-disc pl-5">
                  {outcome.issues.map((i, n) => (
                    <li key={n}>{i.detail}</li>
                  ))}
                </ul>
              </Note>
            )}
            {submit.error && <ErrorNote error={submit.error} />}

            <p className="text-xs text-ink60">
              Saving replaces the current price. If a draft review is already waiting on it, you will be asked to read it again. The
              amounts you see afterwards are the server&apos;s, not a preview.
            </p>
            <div className="flex flex-wrap gap-2">
              <Button type="button" size="sm" variant="outline" disabled={usable.length === 0} onClick={() => setRows((rs) => [...rs, blank()])}>
                Add a line
              </Button>
              <Button type="submit" size="sm" disabled={!valid || submit.busy || usable.length === 0}>
                {submit.busy ? "Saving…" : "Save the price"}
              </Button>
              <Button type="button" size="sm" variant="ghost" disabled={submit.busy} onClick={() => setEditing(false)}>
                Cancel
              </Button>
            </div>
          </form>
        )}
      </div>
    </Panel>
  )
}
