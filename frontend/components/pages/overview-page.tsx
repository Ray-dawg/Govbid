"use client"

import { ClosingPill } from "@/components/opportunity-bits"
import { OnboardingCard } from "@/components/onboarding-card"
import { EmptyState, ErrorNote, Loading, Note, PageHeader, Panel, Pill } from "@/components/kit"
import { api } from "@/lib/api"
import { ago, CHECKPOINT_TEXT, money, severityTone, STAGE_LABEL, words } from "@/lib/format"
import { bidHref, hrefFor } from "@/lib/router"
import { useSystem } from "@/lib/system"
import { haltReason } from "@/lib/tenant-types"
import { useQuery } from "@/lib/use-api"
import { STAGES, type Analytics, type Deadline, type Notification } from "@/lib/types"

export function OverviewPage() {
  const system = useSystem()
  const q = useQuery(
    async () => {
      const [analytics, deadlines, notes] = await Promise.all([
        api.get<Analytics>("/analytics"),
        api.get<{ deadlines: Deadline[] }>("/tracking/deadlines"),
        api.get<{ notifications: Notification[] }>("/notifications", { limit: 6 }),
      ])
      return { analytics, deadlines: deadlines.deadlines, notes: notes.notifications }
    },
    [],
    { pollMs: 30_000 },
  )

  const c = system.controls?.controls
  const usage = system.controls?.usage_today

  return (
    <div className="mx-auto max-w-6xl space-y-4">
      <PageHeader title="Overview" subtitle="What needs you, what is closing, and what the system is allowed to do right now." />

      <OnboardingCard />

      {c && haltReason(c) && (
        <Note tone="warn">
          <strong>{haltReason(c)}</strong>
          {(c.platform_kill_switch || c.tenant_suspended) && (
            <span className="mt-1 block">
              This is not your own kill switch ({c.tenant_kill_switch ? "which is also on" : "which is off"}). Only the platform operator can lift it.
            </span>
          )}
          {!c.platform_kill_switch && !c.tenant_suspended && c.tenant_kill_switch && <span className="mt-1 block">Switch it off in Settings when you are ready.</span>}
        </Note>
      )}
      {c && !c.kill_switch && c.dry_run && (
        <Note tone="accent">
          <strong>Dry-run is on.</strong> The system prepares everything but nothing leaves it: bids and alerts are rehearsed and kept as evidence.
        </Note>
      )}
      {c && !c.kill_switch && !c.dry_run && (
        <Note tone="warn"><strong>Dry-run is off.</strong> Approved bids and alerts can really be sent.</Note>
      )}
      {system.error && (
        <ErrorNote
          error={system.known ? `Could not refresh the system state (${system.error.message}). What is shown below is the last state that was read and may be out of date.` : system.error}
          onRetry={() => void system.reload()}
        />
      )}
      {q.error && q.data && (
        <ErrorNote error={`Could not refresh deadlines and alerts (${q.error.message}). What is shown may be out of date.`} onRetry={() => void q.reload()} />
      )}

      <div className="grid gap-4 lg:grid-cols-2">
        <Panel
          tone={system.waiting ? "warn" : undefined}
          title={`Needs you (${system.waiting})`}
          aside={<a className="text-accent hover:underline" href={hrefFor("queue")}>Open</a>}
        >
          {!system.known ? (
            system.error ? <ErrorNote error={system.error} onRetry={() => void system.reload()} /> : <Loading label="Loading what is waiting on you" />
          ) : system.waiting === 0 ? (
            <EmptyState title="Nothing is waiting on you" />
          ) : (
            <ul className="space-y-2 text-[13px]">
              {system.approvals.slice(0, 4).map((a) => (
                <li key={a.id} className="flex items-center justify-between gap-3">
                  <a href={hrefFor("queue")} className="text-ink90 hover:text-accent">
                    {CHECKPOINT_TEXT[a.checkpoint_type]?.title ?? a.checkpoint_type}
                  </a>
                  <span className="text-xs text-ink50">{ago(a.created_at)}</span>
                </li>
              ))}
              {system.escalations.slice(0, 4).map((e) => (
                <li key={e.id} className="flex items-center justify-between gap-3">
                  <a href={bidHref(e.rfp_id)} className="truncate text-ink90 hover:text-accent">
                    <Pill tone="warn" className="mr-2">{words(e.kind)}</Pill>
                    {e.title}
                  </a>
                  <span className="shrink-0 text-xs text-ink50">{ago(e.created_at)}</span>
                </li>
              ))}
            </ul>
          )}
        </Panel>

        <Panel title="Closing soon" aside={<a className="text-accent hover:underline" href={hrefFor("opportunities")}>All tenders</a>}>
          {q.loading ? (
            <Loading />
          ) : q.error && !q.data ? (
            <ErrorNote error={q.error} onRetry={() => void q.reload()} />
          ) : q.data!.deadlines.length === 0 ? (
            <EmptyState title="No bid in progress is closing">Bids you have said yes to, and not yet submitted, are tracked here.</EmptyState>
          ) : (
            <ul className="space-y-2 text-[13px]">
              {q.data!.deadlines.slice(0, 6).map((d) => (
                <li key={d.rfp_id} className="flex items-center justify-between gap-3">
                  <a href={bidHref(d.rfp_id)} className="min-w-0 truncate text-ink90 hover:text-accent">
                    {d.title}
                    <span className="ml-2 text-xs text-ink50">{STAGE_LABEL[d.stage]}</span>
                  </a>
                  <span className="flex shrink-0 items-center gap-2">
                    {d.waiting_on.length > 0 && <Pill tone="warn" title={d.waiting_on.join("; ")}>waiting on you</Pill>}
                    <ClosingPill iso={d.closing_at} />
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Panel>

        <Panel title="Pipeline">
          {q.data ? (
            <ul className="grid grid-cols-2 gap-x-6 gap-y-1 text-[13px] sm:grid-cols-4">
              {STAGES.map((s) => (
                <li key={s} className="flex items-baseline justify-between gap-2">
                  <a href={hrefFor("opportunities", [], { stage: s })} className="text-ink70 hover:text-accent">{STAGE_LABEL[s]}</a>
                  <span className="tabular-nums text-ink95">{q.data!.analytics.by_stage[s] ?? 0}</span>
                </li>
              ))}
            </ul>
          ) : (
            <Loading />
          )}
        </Panel>

        <Panel title="What the system may spend today">
          {c && usage ? (
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-[13px]">
              <dt className="text-ink60">Tokens used today</dt>
              <dd className="text-right tabular-nums text-ink90">
                {usage.tokens.toLocaleString("en-CA")} of {c.daily_token_budget ? c.daily_token_budget.toLocaleString("en-CA") : "0 (nothing may run)"}
              </dd>
              <dt className="text-ink60">Per bid</dt>
              <dd className="text-right tabular-nums text-ink90">{c.per_bid_token_budget ? c.per_bid_token_budget.toLocaleString("en-CA") : "0 (nothing may run)"}</dd>
              <dt className="text-ink60">Unattended release</dt>
              <dd className="text-right text-ink90">
                {c.autonomous_channels.length && c.unattended_value_cap > 0
                  ? `${c.autonomous_channels.join(", ")} up to ${money(c.unattended_value_cap)}`
                  : "Off: every bid needs your approval"}
              </dd>
            </dl>
          ) : (
            <Loading />
          )}
          {c && c.daily_token_budget === 0 && (
            <p className="mt-2 text-xs text-ink60">Budgets are zero, so no model can run. Set them in Controls when you are ready.</p>
          )}
        </Panel>

        <Panel title="Recent alerts" className="lg:col-span-2" aside={<a className="text-accent hover:underline" href={hrefFor("notifications")}>Inbox</a>}>
          {q.data ? (
            q.data.notes.length === 0 ? (
              <EmptyState title="No alerts yet" />
            ) : (
              <ul className="divide-y divide-ink15 text-[13px]">
                {q.data.notes.map((n) => (
                  <li key={n.id} className="flex items-start justify-between gap-3 py-2">
                    <div className="min-w-0">
                      <Pill tone={severityTone(n.severity)} className="mr-2">{n.severity}</Pill>
                      <span className={n.read_at ? "text-ink70" : "font-medium text-ink95"}>{n.title}</span>
                    </div>
                    <span className="shrink-0 text-xs text-ink50">{ago(n.created_at)}</span>
                  </li>
                ))}
              </ul>
            )
          ) : (
            <Loading />
          )}
        </Panel>
      </div>
    </div>
  )
}
