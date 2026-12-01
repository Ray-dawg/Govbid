"use client"

import { useEffect, useState } from "react"
import { ClosingPill, SubmitPill, VerdictPill, WaitingPills } from "@/components/opportunity-bits"
import { EmptyState, ErrorNote, Loading, PageHeader, Pill } from "@/components/kit"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Input } from "@/components/ui/input"
import { Label as FieldLabel } from "@/components/ui/label"
import { api } from "@/lib/api"
import { LABEL_TEXT, money, STAGE_LABEL, VERDICT_TEXT } from "@/lib/format"
import { bidHref, useQueryParams } from "@/lib/router"
import { useQuery } from "@/lib/use-api"
import { STAGES, type OpportunityList } from "@/lib/types"

const PAGE = 25
const SORTS = [
  ["closing", "Closing soonest"],
  ["newest", "Newest first"],
  ["value", "Largest value"],
] as const

function Select({
  id,
  label,
  value,
  onChange,
  options,
}: {
  id: string
  label: string
  value: string
  onChange: (v: string) => void
  options: [string, string][]
}) {
  return (
    <div className="grid gap-1">
      <FieldLabel htmlFor={id} className="text-xs text-ink60">
        {label}
      </FieldLabel>
      <select
        id={id}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="h-9 rounded-md border border-ink15 bg-ink10 px-2 text-sm text-ink90 outline-none focus-visible:ring-2 focus-visible:ring-accent/50"
      >
        {options.map(([v, t]) => (
          <option key={v} value={v}>
            {t}
          </option>
        ))}
      </select>
    </div>
  )
}

export function OpportunitiesPage() {
  const [params, setParams] = useQueryParams()
  const stage = params.get("stage") ?? ""
  const label = params.get("label") ?? ""
  const verdict = params.get("verdict") ?? ""
  const sort = params.get("sort") ?? "closing"
  const needsYou = params.get("needs_you") === "1"
  const includeClosed = params.get("closed") === "1"
  const page = Math.max(0, Number(params.get("page") ?? 0) || 0)
  const urlQ = params.get("q") ?? ""

  // Typing waits a moment before it asks the server, and the address always shows the current search.
  const [text, setText] = useState(urlQ)
  useEffect(() => setText(urlQ), [urlQ])
  useEffect(() => {
    if (text === urlQ) return
    const t = setTimeout(() => setParams({ q: text || undefined, page: undefined }), 300)
    return () => clearTimeout(t)
  }, [text, urlQ, setParams])

  const q = useQuery(
    () =>
      api.get<OpportunityList>("/opportunities", {
        stage,
        label,
        verdict,
        sort,
        q: urlQ,
        needs_you: needsYou,
        open_only: !includeClosed,
        limit: PAGE,
        offset: page * PAGE,
      }),
    [stage, label, verdict, sort, urlQ, needsYou, includeClosed, page],
  )
  const set = (k: string) => (v: string) => setParams({ [k]: v || undefined, page: undefined })
  const total = q.data?.total ?? 0
  const pages = Math.max(1, Math.ceil(total / PAGE))
  const filtered = !!(stage || label || verdict || urlQ || needsYou || includeClosed)

  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader
        title="Opportunities"
        subtitle="Every tender the system knows about, with how it must be submitted and whether a hard stop applies."
      />

      <form
        role="search"
        onSubmit={(e) => e.preventDefault()}
        className="mb-4 flex flex-wrap items-end gap-3 rounded-lg border border-ink15 bg-card p-3"
      >
        <div className="grid min-w-56 flex-1 gap-1">
          <FieldLabel htmlFor="q" className="text-xs text-ink60">
            Search title, number or department
          </FieldLabel>
          <Input id="q" value={text} onChange={(e) => setText(e.target.value)} placeholder="e.g. cloud, EN578, Health Canada" />
        </div>
        <Select id="stage" label="Stage" value={stage} onChange={set("stage")} options={[["", "Any stage"], ...STAGES.map((s) => [s, STAGE_LABEL[s]] as [string, string])]} />
        <Select
          id="label"
          label="How it is submitted"
          value={label}
          onChange={set("label")}
          options={[["", "Any"], ...(Object.keys(LABEL_TEXT) as (keyof typeof LABEL_TEXT)[]).map((l) => [l, LABEL_TEXT[l].short] as [string, string])]}
        />
        <Select
          id="verdict"
          label="Hard-stop check"
          value={verdict}
          onChange={set("verdict")}
          options={[["", "Any"], ...(Object.keys(VERDICT_TEXT) as (keyof typeof VERDICT_TEXT)[]).map((v) => [v, VERDICT_TEXT[v].short] as [string, string])]}
        />
        <Select id="sort" label="Order" value={sort} onChange={set("sort")} options={SORTS.map(([v, t]) => [v, t])} />
        <div className="flex items-center gap-2 pb-2">
          <Checkbox id="needs" checked={needsYou} onCheckedChange={(v) => setParams({ needs_you: v === true ? "1" : undefined, page: undefined })} />
          <FieldLabel htmlFor="needs" className="text-[13px] font-normal text-ink80">
            Waiting on me
          </FieldLabel>
        </div>
        <div className="flex items-center gap-2 pb-2">
          <Checkbox id="closed" checked={includeClosed} onCheckedChange={(v) => setParams({ closed: v === true ? "1" : undefined, page: undefined })} />
          <FieldLabel htmlFor="closed" className="text-[13px] font-normal text-ink80">
            Include closed
          </FieldLabel>
        </div>
        {filtered && (
          <Button type="button" variant="ghost" size="sm" onClick={() => setParams({ stage: undefined, label: undefined, verdict: undefined, q: undefined, needs_you: undefined, closed: undefined, page: undefined })}>
            Clear filters
          </Button>
        )}
      </form>

      {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} className="mb-3" />}
      {q.loading && <Loading label="Loading opportunities" />}

      {q.data && (
        <>
          <p className="mb-2 text-xs text-ink60" aria-live="polite">
            {total === 0
              ? "No tenders match"
              : q.data.opportunities.length === 0
                ? `${total} tenders, but this page is past the end`
                : `${page * PAGE + 1}–${Math.min(total, page * PAGE + q.data.opportunities.length)} of ${total}`}
            {q.refreshing && " · refreshing"}
          </p>

          {q.data.opportunities.length === 0 ? (
            <div className="rounded-lg border border-ink15 bg-card">
              <EmptyState title={total > 0 ? "This page is past the end of the list" : filtered ? "No tender matches these filters" : "No tenders yet"}>
                {total > 0
                  ? "The list has fewer pages than the address asks for. Go back to the first page."
                  : filtered
                  ? "Loosen a filter, or clear them all."
                  : "Tenders arrive when ingestion is switched on, or when you upload one. Nothing here is invented."}
              </EmptyState>
            </div>
          ) : (
            <div className="overflow-x-auto rounded-lg border border-ink15 bg-card">
              <table className="w-full text-left text-[13px]">
                <caption className="sr-only">Tenders, with how each must be submitted and its hard-stop check</caption>
                <thead className="border-b border-ink15 text-xs text-ink60">
                  <tr>
                    <th scope="col" className="px-3 py-2 font-medium">Tender</th>
                    <th scope="col" className="px-3 py-2 font-medium">Submitted by</th>
                    <th scope="col" className="px-3 py-2 font-medium">Check</th>
                    <th scope="col" className="px-3 py-2 font-medium">Stage</th>
                    <th scope="col" className="px-3 py-2 font-medium">Closing</th>
                    <th scope="col" className="px-3 py-2 text-right font-medium">Value</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-ink15">
                  {q.data.opportunities.map((o) => (
                    <tr key={o.id} className="align-top hover:bg-ink10/60">
                      <td className="max-w-md px-3 py-2.5">
                        <a href={bidHref(o.id)} className="font-medium text-ink95 hover:text-accent">
                          {o.title}
                        </a>
                        <div className="mt-0.5 text-xs text-ink60">
                          <span className="font-mono">{o.solicitation_number ?? "no number"}</span>
                          {o.department && <> · {o.department}</>}
                        </div>
                        <div className="mt-1 flex flex-wrap gap-1">
                          <WaitingPills o={o} />
                          {o.scope_status !== "in_scope" && <Pill tone={o.scope_status === "out_of_scope" ? "warn" : "muted"}>scope: {o.scope_status.replace("_", " ")}</Pill>}
                          {o.rfp_status !== "active" && <Pill tone="warn">{o.rfp_status}</Pill>}
                        </div>
                      </td>
                      <td className="px-3 py-2.5"><SubmitPill label={o.classification} eligible={o.autonomous_eligible} /></td>
                      <td className="px-3 py-2.5"><VerdictPill verdict={o.decision} /></td>
                      <td className="px-3 py-2.5 text-ink80">{STAGE_LABEL[o.stage]}</td>
                      <td className="px-3 py-2.5"><ClosingPill iso={o.closing_date} /></td>
                      <td className="px-3 py-2.5 text-right tabular-nums text-ink80">{money(o.estimated_value)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {pages > 1 && (
            <nav aria-label="Pages" className="mt-3 flex items-center justify-between">
              <Button size="sm" variant="outline" disabled={page === 0} onClick={() => setParams({ page: page - 1 ? String(page - 1) : undefined })}>
                Previous
              </Button>
              <span className="text-xs text-ink60">
                Page {page + 1} of {pages}
              </span>
              <Button size="sm" variant="outline" disabled={page + 1 >= pages} onClick={() => setParams({ page: String(page + 1) })}>
                Next
              </Button>
            </nav>
          )}
        </>
      )}
    </div>
  )
}
