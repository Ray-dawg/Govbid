"use client"

import { useState } from "react"
import { toast } from "sonner"
import { ErrorNote, Hash, KV, Loading, Note, Panel, Pill } from "@/components/kit"
import { Button } from "@/components/ui/button"
import { ExternalLink } from "@/components/bid/shared-bid"
import type { BuildResult, HandoffData, PackageData } from "@/components/bid/shared-sub-bits"
import { api, saveBlob } from "@/lib/api"
import { ago, bytes, fmtDateTime, money, words } from "@/lib/format"
import { useAction, useQuery, type QueryState } from "@/lib/use-api"
import { useRole, VIEWER_REASON } from "@/lib/session"

/** How it will go, in words. */
function PlanView({ data }: { data: PackageData }) {
  const { plan } = data
  const email = plan.channel === "email"
  return (
    <div className="space-y-2">
      <dl>
        <KV k="How it will be sent">
          {email ? "By email to the address the tender names" : "Hand-off: a person submits it; the system will not send it"}
        </KV>
        <KV k="Destination" mono={!!plan.destination}>
          {plan.destination ?? (email ? "—" : "None: the tender is submitted by a person, by the method it describes")}
        </KV>
        <KV k="Mode">
          {plan.mode === "dry_run" ? (
            <Pill tone="accent">DRY-RUN: a rehearsal, nothing is sent</Pill>
          ) : (
            <Pill tone="warn">LIVE: an approved package really goes out</Pill>
          )}
        </KV>
        <KV k="Bid value (the largest the bid states)">{money(plan.bid_value)}</KV>
        <KV k="Can it go without a person?">
          {plan.unattended ? "Yes: it qualifies to be released without waiting for a person" : "No: a person approves and releases it"}
        </KV>
      </dl>
      {plan.reasons.length > 0 && (
        <div>
          <div className="text-xs font-medium text-ink70">Why it is {plan.unattended ? "unattended" : "not unattended"}, or goes by hand</div>
          <ul className="mt-1 list-disc space-y-0.5 pl-5 text-[13px] text-ink80">
            {plan.reasons.map((r, i) => (
              <li key={i}>{r}</li>
            ))}
          </ul>
        </div>
      )}
      {data.channel_problems.length > 0 && (
        <Note tone="warn">
          <div className="font-medium">A live send could not be made right now:</div>
          <ul className="mt-1 list-disc pl-5">
            {data.channel_problems.map((p, i) => (
              <li key={i}>{p}</li>
            ))}
          </ul>
        </Note>
      )}
    </div>
  )
}

function Handoff({ bidId }: { bidId: string }) {
  const q = useQuery(() => api.get<HandoffData>(`/bids/${bidId}/handoff`), [bidId])
  return (
    <div className="space-y-2 border-t border-ink15 pt-3">
      <h3 className="text-[13px] font-semibold text-ink95">Hand-off: what the person submitting needs</h3>
      {q.loading && <Loading label="Loading the hand-off" />}
      {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} />}
      {q.data && (
        <div className="space-y-2 text-[13px] text-ink80">
          <ol className="list-decimal space-y-1 pl-5">
            {q.data.how_to_submit.map((s, i) => (
              <li key={i}>{s}</li>
            ))}
          </ol>
          <dl>
            <KV k="Closes">
              {q.data.tender.closing_at ? fmtDateTime(q.data.tender.closing_at) : "—"}
              {q.data.tender.hours_to_close !== null ? ` (${q.data.tender.hours_to_close} hours from now)` : ""}
            </KV>
            {q.data.tender.notice_url && (
              <KV k="Notice">
                <ExternalLink href={q.data.tender.notice_url}>{q.data.tender.notice_url}</ExternalLink>
              </KV>
            )}
            {Object.values(q.data.tender.contact).some(Boolean) && (
              <KV k="Contact">{Object.values(q.data.tender.contact).filter(Boolean).join(", ")}</KV>
            )}
          </dl>
          {q.data.classification && q.data.classification.blockers.length > 0 && (
            <div>
              <div className="text-xs font-medium text-ink70">Why the system will not send this by itself</div>
              <ul className="list-disc pl-5">
                {q.data.classification.blockers.map((b, i) => (
                  <li key={i}>{b}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

export function PackagePanel({ bidId, pkg, onChanged }: { bidId: string; pkg: QueryState<PackageData>; onChanged: () => void }) {
  const [built, setBuilt] = useState<BuildResult | null>(null)
  const { canWork } = useRole()
  const build = useAction(async () => {
    const res = await api.post<BuildResult>(`/bids/${bidId}/package`)
    setBuilt(res)
    await pkg.reload()
    onChanged()
    toast[res.ready ? "success" : "error"](res.ready ? "The package is built and passes its checks." : "The package cannot be built yet. The reasons are shown.")
    return res
  })
  const open = useAction(async (name: string) => {
    const { blob, filename } = await api.blob(`/bids/${bidId}/package/files/${encodeURIComponent(name)}`)
    saveBlob(blob, filename ?? name)
  })

  const data = pkg.data
  const p = data?.package ?? null
  const issues = p?.issues ?? []

  return (
    <Panel
      title="The package and how it will be sent"
      aside={
        <Button size="sm" variant="outline" disabled={build.busy || !canWork} title={canWork ? undefined : VIEWER_REASON} onClick={() => void build.run()}>
          {build.busy ? "Building…" : "Build the package now"}
        </Button>
      }
    >
      <div className="space-y-4">
        {pkg.loading && <Loading label="Loading the package" />}
        {pkg.error && <ErrorNote error={pkg.error} onRetry={() => void pkg.reload()} />}
        {build.error && <ErrorNote error={build.error} />}

        {data && <PlanView data={data} />}

        {built && !built.ready && (
          <Note tone="warn">
            <div className="font-medium">The package cannot be sent yet. What stands in the way:</div>
            <ul className="mt-1 list-disc pl-5">
              {built.blockers.map((b, i) => (
                <li key={i}>{b}</li>
              ))}
            </ul>
          </Note>
        )}

        {data && !p && (
          <p className="text-sm text-ink70">
            No package has been built for this bid yet. The engine builds it by itself when the bid reaches &quot;Ready to submit&quot;; you
            can also build it now to see what is missing.
          </p>
        )}

        {p && (
          <div className="space-y-2 border-t border-ink15 pt-3">
            <div className="flex flex-wrap items-center gap-2">
              <Pill tone={p.status === "ready" ? "ok" : "warn"}>{p.status === "ready" ? "Package ready" : `Package ${words(p.status)}`}</Pill>
              <span className="text-xs text-ink60">
                built by {p.created_by ?? "—"} · {p.created_at ? `${fmtDateTime(p.created_at)} (${ago(p.created_at)})` : "—"}
              </span>
              <span className="flex items-center gap-1 text-xs text-ink60">
                version <Hash value={p.sha256} />
              </span>
            </div>
            {issues.length > 0 && (
              <Note tone="warn">
                <div className="font-medium">The build was blocked:</div>
                <ul className="mt-1 list-disc pl-5">
                  {issues.map((i, n) => (
                    <li key={n}>
                      <span className="font-medium">{words(i.code)}:</span> {i.detail}
                    </li>
                  ))}
                </ul>
              </Note>
            )}
            {p.manifest.files.length > 0 && (
              <ul className="divide-y divide-ink15 rounded-md border border-ink15">
                {p.manifest.files.map((f) => (
                  <li key={f.name} className="flex flex-wrap items-center justify-between gap-3 px-3 py-2">
                    <div className="min-w-0 text-[13px]">
                      <span className="font-mono text-xs text-ink90">{f.name}</span>
                      <div className="text-xs text-ink60">
                        {words(f.role)} · {bytes(f.bytes)}
                        {f.pages ? ` · ${f.pages} page${f.pages === 1 ? "" : "s"}` : ""} · fingerprint <Hash value={f.sha256} />
                        {f.origin ? ` · ${f.origin === "generated" ? "made by the system" : "supplied by a person"}` : ""}
                      </div>
                    </div>
                    <Button size="sm" variant="outline" disabled={open.busy || p.status !== "ready"} onClick={() => void open.run(f.name)}>
                      Open
                    </Button>
                  </li>
                ))}
              </ul>
            )}
            {open.error && <ErrorNote error={open.error} />}
            {p.manifest.email && (
              <details className="rounded-md border border-ink15 bg-ink10 p-3 text-[13px]">
                <summary className="cursor-pointer text-ink80">The email, exactly as it would go</summary>
                <div className="mt-2 text-xs text-ink60">
                  Subject: <span className="text-ink90">{p.manifest.email.subject}</span>
                </div>
                <pre className="mt-2 whitespace-pre-wrap font-sans text-ink90">{p.manifest.email.body}</pre>
              </details>
            )}
          </div>
        )}

        {data?.plan.channel === "manual" && <Handoff bidId={bidId} />}
      </div>
    </Panel>
  )
}
