"use client"

import { useState } from "react"
import { toast } from "sonner"
import { ConfirmDialog } from "@/components/confirm-dialog"
import { EmptyState, ErrorNote, KV, Loading, Note, PageHeader, Panel, Pill } from "@/components/kit"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Label as FieldLabel } from "@/components/ui/label"
import { api } from "@/lib/api"
import { ago, closing, closingTone, fmtDateTime, severityTone, STAGE_LABEL, words } from "@/lib/format"
import { bidHref, useQueryParams } from "@/lib/router"
import { useSystem } from "@/lib/system"
import { useAction, useQuery } from "@/lib/use-api"
import type { Channels, Deadline, DeliveryInfo, Notification, Severity } from "@/lib/types"
import { useRole, VIEWER_REASON } from "@/lib/session"

// The inbox. An alert is always kept here. Whether it also left the system (email, WhatsApp) is a separate
// fact, shown in words for every channel, because "an alert exists" and "someone was told" are not the same.

const KINDS = [
  "deadline",
  "escalation",
  "approval",
  "tender_change",
  "submission",
  "acknowledgement",
  "outcome",
  "award_notice",
  "followup",
  "intel",
  "test",
] as const

const SEVERITY_WORD: Record<Severity, string> = {
  urgent: "Urgent",
  attention: "Needs attention",
  info: "For information",
}

const CHANNEL_WORD = { email: "Email", whatsapp: "WhatsApp" } as const

const SELECT_CLASS =
  "h-9 rounded-md border border-ink15 bg-ink10 px-2 text-sm text-ink90 outline-none focus-visible:ring-2 focus-visible:ring-accent/50"

/** What became of one delivery, in words that say whether anything actually left the system. */
function deliveryText(d: { channel: string; status: string; destination: string | null; error: string | null }): {
  text: string
  tone: "ok" | "warn" | "muted" | "accent"
} {
  const where = d.destination ? ` to ${d.destination}` : ""
  switch (d.status) {
    case "would_send":
      return { text: `Dry run: it would have been sent${where}. Nothing was sent.`, tone: "muted" }
    case "sent":
      return { text: `Sent${where}.`, tone: "ok" }
    case "pending":
      return { text: `Waiting to be sent${where}. Not sent yet.`, tone: "accent" }
    case "sending":
      return { text: `Being sent now${where}. Not confirmed yet.`, tone: "accent" }
    case "suppressed":
      return { text: `Not sent, on purpose${d.error ? `: ${d.error}` : "."}`, tone: "muted" }
    case "unknown":
      return {
        text: `Unknown: the connection failed while sending${where}, so it may have been delivered. It is never retried automatically.${d.error ? ` (${d.error})` : ""}`,
        tone: "warn",
      }
    case "failed":
      return { text: `Failed: definitely not sent${d.error ? `: ${d.error}` : "."}`, tone: "warn" }
    default:
      return { text: `${words(d.status)}${d.error ? `: ${d.error}` : ""}`, tone: "muted" }
  }
}

function Deliveries({ items }: { items: DeliveryInfo[] }) {
  if (items.length === 0) {
    return <p className="text-xs text-ink50">Inbox only: no email or WhatsApp delivery was created for this alert.</p>
  }
  return (
    <ul className="space-y-1">
      {items.map((d) => {
        const t = deliveryText(d)
        return (
          <li key={d.channel} className="flex flex-wrap items-baseline gap-2 text-xs text-ink70">
            <Pill tone={t.tone}>{CHANNEL_WORD[d.channel] ?? d.channel}</Pill>
            <span>{t.text}</span>
          </li>
        )
      })}
    </ul>
  )
}

function NotificationRow({ n, onChanged }: { n: Notification; onChanged: () => Promise<void> }) {
  const read = useAction(async () => api.post(`/notifications/${n.id}/read`))
  const { canWork } = useRole()
  return (
    <li className={n.read_at ? "bg-transparent" : "bg-accent/5"}>
      <article className="grid gap-1.5 px-4 py-3" aria-label={`${SEVERITY_WORD[n.severity]}: ${n.title}`}>
        <div className="flex flex-wrap items-center gap-2">
          <Pill tone={severityTone(n.severity)}>{SEVERITY_WORD[n.severity]}</Pill>
          <Pill>{words(n.kind)}</Pill>
          <Pill tone={n.read_at ? "muted" : "accent"}>{n.read_at ? "Read" : "Unread"}</Pill>
          <time className="text-xs text-ink50" dateTime={n.created_at} title={fmtDateTime(n.created_at)}>
            {ago(n.created_at)}
          </time>
        </div>
        <div className="text-sm font-medium text-ink95">{n.title}</div>
        {n.body && <p className="whitespace-pre-wrap text-[13px] text-ink80">{n.body}</p>}
        {n.rfp_id && (
          <a href={bidHref(n.rfp_id)} className="text-[13px] text-accent hover:underline">
            Open the bid: {n.bid_title ?? "tender"}
            {n.solicitation_number && <span className="ml-1 font-mono text-[11px] text-ink50">{n.solicitation_number}</span>}
          </a>
        )}
        <Deliveries items={n.deliveries} />
        <div className="flex flex-wrap items-center gap-2">
          {n.read_at ? (
            <span className="text-xs text-ink50">
              Read by {n.read_by ?? "someone"} {ago(n.read_at)}
            </span>
          ) : (
            <Button
              size="sm"
              variant="outline"
              disabled={read.busy || !canWork}
              title={canWork ? undefined : VIEWER_REASON}
              onClick={() =>
                void (async () => {
                  const r = await read.run()
                  if (r !== undefined) await onChanged()
                })()
              }
            >
              {read.busy ? "Marking…" : "Mark as read"}
            </Button>
          )}
        </div>
        {read.error && <ErrorNote error={read.error} />}
      </article>
    </li>
  )
}

interface TestResult {
  id: string | null
  deliveries: { channel: string; status: string; destination: string | null; error: string | null }[]
  held: boolean
}

function ChannelsPanel({ onSent }: { onSent: () => Promise<void> }) {
  const q = useQuery(() => api.get<Channels>("/notifications/channels"), [])
  const [confirming, setConfirming] = useState(false)
  const [severity, setSeverity] = useState<Severity>("attention")
  const [result, setResult] = useState<TestResult | null>(null)
  const { canWork } = useRole()
  const test = useAction(async (s: Severity) => api.post<TestResult>("/notifications/test", { severity: s }))

  if (q.loading) return <Loading label="Checking the alert channels" />
  if (q.error && !q.data) return <ErrorNote error={q.error} onRetry={() => void q.reload()} />
  const c = q.data!

  return (
    <Panel title="Where alerts can go" aside={q.refreshing ? "refreshing" : undefined}>
      {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} className="mb-3" />}
      <Note tone={c.would_leave_the_system ? "warn" : "muted"} className="mb-3">
        {c.kill_switch
          ? "The kill switch is ON: nothing is sent anywhere. Alerts are still kept in this inbox."
          : c.dry_run
            ? "Dry-run is ON: alerts are kept here and the message that WOULD have gone out is recorded, but nothing is sent."
            : "Dry-run is OFF and the kill switch is off: ready channels will really send alerts."}
        <span className="ml-1 font-medium">
          {c.would_leave_the_system ? "Alerts would leave the system." : "Nothing would leave the system."}
        </span>
      </Note>
      <dl className="divide-y divide-ink15">
        {(["email", "whatsapp"] as const).map((ch) => (
          <div key={ch} className="py-2">
            <KV k={CHANNEL_WORD[ch]}>
              {c[ch].ready ? <Pill tone="ok">Ready</Pill> : <Pill tone="warn">Problem</Pill>}
            </KV>
            <KV k="Destination" mono>
              {c[ch].destination ?? "none configured"}
            </KV>
            {c[ch].problem && <p className="text-xs text-ink70">{c[ch].problem}</p>}
            {c[ch].note && <p className="text-xs text-ink50">{c[ch].note}</p>}
          </div>
        ))}
        <div className="py-2">
          <KV k="Sent outside only from severity">{SEVERITY_WORD[c.external_min_severity]}</KV>
          <KV k="Cap per channel per day">{c.max_per_day_per_channel}</KV>
        </div>
      </dl>

      <div className="mt-3 flex flex-wrap items-end gap-3">
        <div className="grid gap-1">
          <FieldLabel htmlFor="test-sev" className="text-xs text-ink60">
            Test alert severity
          </FieldLabel>
          <select id="test-sev" className={SELECT_CLASS} value={severity} onChange={(e) => setSeverity(e.target.value as Severity)}>
            {(["info", "attention", "urgent"] as const).map((s) => (
              <option key={s} value={s}>
                {SEVERITY_WORD[s]}
              </option>
            ))}
          </select>
        </div>
        <Button
          variant="outline"
          disabled={test.busy || !canWork}
          title={canWork ? undefined : VIEWER_REASON}
          onClick={() => {
            test.clear()
            setConfirming(true)
          }}
        >
          Send a test alert
        </Button>
      </div>
      <p className="mt-1 text-xs text-ink50">A test alert obeys dry-run and the kill switch exactly like a real one.</p>

      {result && (
        <div className="mt-3 rounded-md border border-ink15 p-3" role="status" aria-live="polite">
          <div className="mb-1 text-[13px] font-medium text-ink90">Result of the test alert</div>
          <p className="text-xs text-ink60">It was added to the inbox.</p>
          {result.held && <p className="mt-1 text-xs text-ink80">The kill switch is on, so no delivery was attempted.</p>}
          {result.deliveries.length === 0 ? (
            <p className="mt-1 text-xs text-ink70">
              No email or WhatsApp delivery was created for it. Outside delivery needs a configured channel and a severity
              at or above &quot;{SEVERITY_WORD[c.external_min_severity]}&quot;.
            </p>
          ) : (
            <ul className="mt-1 space-y-1">
              {result.deliveries.map((d) => {
                const t = deliveryText(d)
                return (
                  <li key={d.channel} className="flex flex-wrap items-baseline gap-2 text-xs text-ink70">
                    <Pill tone={t.tone}>{CHANNEL_WORD[d.channel as keyof typeof CHANNEL_WORD] ?? d.channel}</Pill>
                    <span>{t.text}</span>
                  </li>
                )
              })}
            </ul>
          )}
        </div>
      )}

      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title="Send a test alert?"
        description={
          c.would_leave_the_system ? (
            <p className="font-medium text-warn">
              Dry-run is off and the kill switch is off, so this test alert WILL be sent for real to every ready channel
              above (subject to the daily cap).
            </p>
          ) : c.kill_switch ? (
            <p>The kill switch is on: the test alert is kept in the inbox and nothing is attempted outside.</p>
          ) : (
            <p>Dry-run is on: the test alert is kept in the inbox and the message that would have gone out is recorded. Nothing is sent.</p>
          )
        }
        confirmLabel="Send test alert"
        busyLabel="Sending…"
        busy={test.busy}
        error={test.error}
        onConfirm={() =>
          void (async () => {
            const r = await test.run(severity)
            if (r) {
              setResult(r)
              setConfirming(false)
              toast.success("Test alert created.")
              await onSent()
            }
          })()
        }
      />
    </Panel>
  )
}

function DeadlinesPanel() {
  const q = useQuery(() => api.get<{ deadlines: Deadline[]; reminder_hours: number[] }>("/tracking/deadlines"), [], { pollMs: 60_000 })
  return (
    <Panel title="Upcoming deadlines">
      {q.loading && <Loading label="Loading deadlines" />}
      {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} />}
      {q.data &&
        (q.data.deadlines.length === 0 ? (
          <EmptyState title="No bids in progress have a closing time">Deadlines appear here for every bid still in progress.</EmptyState>
        ) : (
          <>
            <ul className="divide-y divide-ink15">
              {q.data.deadlines.map((d) => {
                const c = closing(d.closing_at)
                return (
                  <li key={d.rfp_id} className="grid gap-1 py-2.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <Pill tone={closingTone(c)}>{d.closed ? "Closed" : `Closes ${c.text}`}</Pill>
                      <Pill tone={severityTone(d.severity)}>{SEVERITY_WORD[d.severity]}</Pill>
                      <span className="text-xs text-ink50">{STAGE_LABEL[d.stage] ?? d.stage}</span>
                    </div>
                    <a href={bidHref(d.rfp_id)} className="text-[13px] font-medium text-ink95 hover:text-accent">
                      {d.title}
                      {d.solicitation_number && <span className="ml-2 font-mono text-[11px] font-normal text-ink50">{d.solicitation_number}</span>}
                    </a>
                    <div className="text-xs text-ink60">{fmtDateTime(d.closing_at)}</div>
                    {d.waiting_on.length > 0 && <div className="text-xs text-ink70">Waiting on: {d.waiting_on.join("; ")}</div>}
                  </li>
                )
              })}
            </ul>
            {q.data.reminder_hours.length > 0 && (
              <p className="mt-2 text-xs text-ink50">
                Reminders are raised {q.data.reminder_hours.join(", ")} hours before closing.
              </p>
            )}
          </>
        ))}
    </Panel>
  )
}

export function NotificationsPage() {
  const system = useSystem()
  const [params, setParams] = useQueryParams()
  const unreadOnly = params.get("unread") === "1"
  const kind = params.get("kind") ?? ""
  const bidId = params.get("bid") ?? ""
  const limit = Number(params.get("limit") ?? 100) || 100

  const q = useQuery(
    () => api.get<{ notifications: Notification[]; unread: number }>("/notifications", { unread: unreadOnly, kind, bid_id: bidId, limit }),
    [unreadOnly, kind, bidId, limit],
    { pollMs: 30_000 },
  )
  const refresh = async () => {
    await Promise.all([q.reload(), system.reload()])
  }
  const readAll = useAction(async () => api.post<{ marked: number }>("/notifications/read-all"))
  const { canWork } = useRole()
  const filtered = unreadOnly || !!kind || !!bidId

  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader
        title="Notifications"
        subtitle="Every alert is kept here. Whether it also left the system by email or WhatsApp is shown on each one."
        actions={
          <Button
            variant="outline"
            size="sm"
            disabled={readAll.busy || !canWork || (q.data?.unread ?? 0) === 0}
            title={canWork ? undefined : VIEWER_REASON}
            onClick={() =>
              void (async () => {
                // The server marks EVERY unread alert, not only the ones these filters show: say so first.
                if (filtered && !window.confirm("This marks every unread alert as read, including ones the current filters hide. Continue?")) return
                const r = await readAll.run()
                if (r) {
                  toast.success(`${r.marked} marked as read.`)
                  await refresh()
                }
              })()
            }
          >
            {readAll.busy ? "Marking…" : filtered ? "Mark ALL unread as read…" : "Mark all as read"}
          </Button>
        }
      />
      {readAll.error && <ErrorNote error={readAll.error} className="mb-3" />}

      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_22rem]">
        <div className="min-w-0">
          <form role="search" aria-label="Filter notifications" onSubmit={(e) => e.preventDefault()} className="mb-3 flex flex-wrap items-end gap-3 rounded-lg border border-ink15 bg-card p-3">
            <div className="grid gap-1">
              <FieldLabel htmlFor="n-kind" className="text-xs text-ink60">
                Kind
              </FieldLabel>
              <select id="n-kind" className={SELECT_CLASS} value={kind} onChange={(e) => setParams({ kind: e.target.value || undefined })}>
                <option value="">Any kind</option>
                {KINDS.map((k) => (
                  <option key={k} value={k}>
                    {words(k)}
                  </option>
                ))}
              </select>
            </div>
            <div className="grid gap-1">
              <FieldLabel htmlFor="n-limit" className="text-xs text-ink60">
                Show at most
              </FieldLabel>
              <select id="n-limit" className={SELECT_CLASS} value={String(limit)} onChange={(e) => setParams({ limit: e.target.value === "100" ? undefined : e.target.value })}>
                {[50, 100, 250, 500].map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </select>
            </div>
            <div className="flex items-center gap-2 pb-2">
              <Checkbox id="n-unread" checked={unreadOnly} onCheckedChange={(v) => setParams({ unread: v === true ? "1" : undefined })} />
              <FieldLabel htmlFor="n-unread" className="text-[13px] font-normal text-ink80">
                Unread only
              </FieldLabel>
            </div>
            {bidId && (
              <div className="flex items-center gap-2 pb-1 text-[13px] text-ink80">
                One bid only
                <Button type="button" size="sm" variant="ghost" onClick={() => setParams({ bid: undefined })}>
                  Show all bids
                </Button>
              </div>
            )}
            {filtered && (
              <Button type="button" size="sm" variant="ghost" onClick={() => setParams({ kind: undefined, unread: undefined, bid: undefined })}>
                Clear filters
              </Button>
            )}
          </form>

          {q.loading && <Loading label="Loading notifications" />}
          {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} className="mb-3" />}
          {q.data && (
            <>
              <p className="mb-2 text-xs text-ink60" aria-live="polite">
                {q.data.notifications.length} shown · {q.data.unread} unread in total
                {q.refreshing && " · refreshing"}
              </p>
              {q.data.notifications.length === 0 ? (
                <div className="rounded-lg border border-ink15 bg-card">
                  <EmptyState title={filtered ? "No alert matches these filters" : "No alerts yet"}>
                    {filtered ? "Loosen a filter, or clear them all." : "Alerts appear here when a deadline nears, something needs you, or a tender changes."}
                  </EmptyState>
                </div>
              ) : (
                <ul className="divide-y divide-ink15 overflow-hidden rounded-lg border border-ink15 bg-card">
                  {q.data.notifications.map((n) => (
                    <NotificationRow key={n.id} n={n} onChanged={refresh} />
                  ))}
                </ul>
              )}
            </>
          )}
        </div>

        <div className="space-y-5">
          <ChannelsPanel onSent={refresh} />
          <DeadlinesPanel />
        </div>
      </div>
    </div>
  )
}
