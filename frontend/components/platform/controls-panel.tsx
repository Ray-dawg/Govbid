"use client"

import { useState, type FormEvent } from "react"
import { ErrorNote, Note, PageHeader, Panel, Pill } from "@/components/kit"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { fmtDateTime } from "@/lib/format"
import { platformApi, type ControlsChange, type PlatformControls } from "@/lib/platform-api"
import { usePlatformAction, usePlatformQuery } from "./hooks"
import { Await, PlatformConfirm, fmtInt, fmtUsd } from "./ui"

const INT = /^\d+$/
const DECIMAL = /^\d+(\.\d+)?$/

/**
 * Turn what was typed into only what changed, with the right types (an integer for tokens, a number for dollars,
 * a boolean for the switch). Returns a problem in words instead when something typed is not valid.
 */
export function buildControlsChange(
  current: PlatformControls,
  typed: { tokens: string; spend: string },
): { change: ControlsChange; problem: string | null } {
  const change: ControlsChange = {}
  const tokens = typed.tokens.trim()
  if (tokens !== "") {
    if (!INT.test(tokens)) return { change, problem: "The daily token ceiling must be a whole number, 0 or more." }
    const n = Number(tokens)
    if (!Number.isSafeInteger(n)) return { change, problem: "The daily token ceiling is too large." }
    if (n !== current.daily_token_ceiling) change.daily_token_ceiling = n
  }
  const spend = typed.spend.trim()
  if (spend !== "") {
    if (!DECIMAL.test(spend)) return { change, problem: "The daily spend ceiling must be an amount in dollars, 0 or more." }
    const n = Number(spend)
    if (!Number.isFinite(n)) return { change, problem: "The daily spend ceiling is too large." }
    if (n !== Number(current.daily_spend_ceiling_usd)) change.daily_spend_ceiling_usd = n
  }
  return { change, problem: null }
}

function consequences(current: PlatformControls, change: ControlsChange): string[] {
  const out: string[] = []
  if (change.kill_switch === true) out.push("Kill switch ON: this halts every business. Nothing runs and nothing is sent for any of them, whatever their own settings say.")
  if (change.kill_switch === false) out.push("Kill switch OFF: every business may run again, within its own controls and the ceilings below.")
  if (change.daily_token_ceiling !== undefined) {
    const to = change.daily_token_ceiling
    out.push(
      to === 0
        ? "Daily token ceiling 0: nothing may be spent, for any business."
        : `Daily token ceiling ${to < (current.daily_token_ceiling ?? Infinity) ? "lowered" : "raised"} to ${fmtInt(to)} tokens; it applies over every business's own budget.`,
    )
  }
  if (change.daily_spend_ceiling_usd !== undefined) {
    const to = change.daily_spend_ceiling_usd
    out.push(
      to === 0
        ? "Daily spend ceiling $0: nothing may be spent, for any business."
        : `Daily spend ceiling ${to < Number(current.daily_spend_ceiling_usd ?? Infinity) ? "lowered" : "raised"} to ${fmtUsd(to)}; it applies over every business's own budget.`,
    )
  }
  if (change.unattended_release_enabled === true)
    out.push("Unattended release ON: a business that has opted in may let a bid go with no person releasing it, inside its own limits. Every business's own settings still apply.")
  if (change.unattended_release_enabled === false)
    out.push("Unattended release OFF: every bid, for every business, is released by a person.")
  if (change.whatsapp_enabled === true)
    out.push("WhatsApp ON: a business may register numbers, and the platform may verify them. Alerts may then go by WhatsApp as well as email.")
  if (change.whatsapp_enabled === false) out.push("WhatsApp OFF: nothing is received from or sent to WhatsApp for any business. Alerts go by email only.")
  if (change.retention_days !== undefined)
    out.push(`Retention ${change.retention_days} days: a business closed from now on is deleted for good ${change.retention_days} days after it is closed. Businesses already closed keep the date they were given.`)
  return out
}

function ControlsForm({
  controls,
  saved,
  onSaved,
  onEdit,
}: {
  controls: PlatformControls
  saved: boolean
  onSaved: (c: PlatformControls) => void
  onEdit: () => void
}) {
  const [tokens, setTokens] = useState(controls.daily_token_ceiling === null ? "" : String(controls.daily_token_ceiling))
  const [spend, setSpend] = useState(controls.daily_spend_ceiling_usd === null ? "" : String(controls.daily_spend_ceiling_usd))
  const [problem, setProblem] = useState<string | null>(null)
  const [retention, setRetention] = useState(String(controls.retention_days))
  const [pending, setPending] = useState<ControlsChange | null>(null)
  const update = usePlatformAction((change: ControlsChange) => platformApi.updateControls(change))

  const ask = (change: ControlsChange) => {
    onEdit()
    update.clear()
    setPending(change)
  }

  const saveCeilings = (e: FormEvent) => {
    e.preventDefault()
    onEdit()
    const built = buildControlsChange(controls, { tokens, spend })
    setProblem(built.problem)
    if (built.problem) return
    if (Object.keys(built.change).length === 0) {
      setProblem("Nothing changed: the ceilings are the same as the current ones.")
      return
    }
    ask(built.change)
  }

  const confirm = async () => {
    if (!pending) return
    const answer = await update.run(pending)
    if (answer) {
      setPending(null)
      onSaved(answer.controls)
    }
  }

  return (
    <div className="space-y-4">
      <Panel title="Platform kill switch" tone={controls.kill_switch ? "warn" : undefined}>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="mb-1">
              {controls.kill_switch ? <Pill tone="warn">Kill switch ON: every business is halted</Pill> : <Pill tone="ok">Kill switch off</Pill>}
            </div>
            <p className="max-w-xl text-[13px] text-ink70">
              The platform kill switch overrides every business. While it is on, nothing runs and nothing is sent for any business, whatever that business has set.
            </p>
          </div>
          {controls.kill_switch ? (
            <Button variant="outline" onClick={() => ask({ kill_switch: false })}>
              Turn kill switch off
            </Button>
          ) : (
            <Button className="bg-warn text-white hover:bg-warn/90" onClick={() => ask({ kill_switch: true })}>
              Turn kill switch on
            </Button>
          )}
        </div>
      </Panel>

      <Panel title="Daily ceilings">
        <form onSubmit={saveCeilings} className="grid gap-3 md:grid-cols-2" aria-label="Daily ceilings" noValidate>
          <div className="grid gap-1.5">
            <Label htmlFor="token-ceiling">Daily token ceiling</Label>
            <Input id="token-ceiling" inputMode="numeric" value={tokens} onChange={(e) => setTokens(e.target.value)} />
            <p className="text-[11px] text-ink50">Now: {controls.daily_token_ceiling === null ? "not set" : fmtInt(controls.daily_token_ceiling)}. Whole tokens.</p>
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor="spend-ceiling">Daily spend ceiling (USD)</Label>
            <Input id="spend-ceiling" inputMode="decimal" value={spend} onChange={(e) => setSpend(e.target.value)} />
            <p className="text-[11px] text-ink50">Now: {controls.daily_spend_ceiling_usd === null ? "not set" : fmtUsd(controls.daily_spend_ceiling_usd)}.</p>
          </div>
          <Note tone="muted" className="md:col-span-2">
            These ceilings override every business&apos;s own budget. A ceiling of 0 means nothing may be spent.
          </Note>
          {problem && <ErrorNote className="md:col-span-2" error={problem} />}
          {saved && (
            <Note tone="ok" className="md:col-span-2">
              <span role="status">Saved. The platform controls now read as shown above.</span>
            </Note>
          )}
          <div className="md:col-span-2">
            <Button type="submit">Review and save ceilings</Button>
          </div>
        </form>
      </Panel>

      <Panel title="Platform policy">
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="max-w-xl">
              <div className="mb-1">
                {controls.unattended_release_enabled ? <Pill tone="warn">Unattended release ON</Pill> : <Pill tone="ok">Every bid is released by a person</Pill>}
              </div>
              <p className="text-[13px] text-ink70">
                Off by default. While it is off, no business setting can let a bid go without a person releasing it.
              </p>
            </div>
            <Button variant="outline" onClick={() => ask({ unattended_release_enabled: !controls.unattended_release_enabled })}>
              {controls.unattended_release_enabled ? "Turn unattended release off" : "Turn unattended release on"}
            </Button>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="max-w-xl">
              <div className="mb-1">
                {controls.whatsapp_enabled ? <Pill tone="warn">WhatsApp ON</Pill> : <Pill tone="ok">Email alerts only</Pill>}
              </div>
              <p className="text-[13px] text-ink70">Off by default. While it is off, WhatsApp is not available to any business.</p>
            </div>
            <Button variant="outline" onClick={() => ask({ whatsapp_enabled: !controls.whatsapp_enabled })}>
              {controls.whatsapp_enabled ? "Turn WhatsApp off" : "Turn WhatsApp on"}
            </Button>
          </div>
          <form
            className="flex flex-wrap items-end gap-3"
            aria-label="Retention"
            noValidate
            onSubmit={(e) => {
              e.preventDefault()
              onEdit()
              const n = Number(retention.trim())
              if (!INT.test(retention.trim()) || n < 1 || n > 3650) return setProblem("Retention must be a whole number of days, from 1 to 3650.")
              if (n === controls.retention_days) return setProblem("Nothing changed: retention is already that many days.")
              setProblem(null)
              ask({ retention_days: n })
            }}
          >
            <div className="grid gap-1.5">
              <Label htmlFor="retention-days">Days a closed business is kept before deletion</Label>
              <Input id="retention-days" inputMode="numeric" value={retention} onChange={(e) => setRetention(e.target.value)} className="w-32" />
              <p className="text-[11px] text-ink50">Now: {controls.retention_days} days. Deletion is permanent and cannot be undone.</p>
            </div>
            <Button type="submit" variant="outline">
              Review and save retention
            </Button>
          </form>
        </div>
      </Panel>

      <p className="text-[12px] text-ink60">
        Last changed {fmtDateTime(controls.updated_at)} by {controls.updated_by ?? "—"}.
      </p>

      <PlatformConfirm
        open={pending !== null}
        onOpenChange={(o) => {
          if (!o) {
            setPending(null)
            update.clear()
          }
        }}
        title="Change the platform controls?"
        description={
          <>
            <p>These controls override every business. This will:</p>
            <ul className="list-disc space-y-1 pl-5">
              {pending && consequences(controls, pending).map((line) => <li key={line}>{line}</li>)}
            </ul>
          </>
        }
        confirmLabel="Apply change"
        busyLabel="Applying…"
        busy={update.busy}
        error={update.error}
        danger={pending?.kill_switch === true || pending?.unattended_release_enabled === true}
        onConfirm={() => void confirm()}
      />
    </div>
  )
}

export function ControlsPanel() {
  const q = usePlatformQuery(() => platformApi.controls(), [])
  const [override, setOverride] = useState<PlatformControls | null>(null)
  const [saved, setSaved] = useState(false)
  return (
    <div className="space-y-4">
      <PageHeader title="Platform controls" subtitle="The kill switch and spending ceilings that override every business." />
      <Await query={q} label="Loading controls">
        {({ controls }) => {
          const current = override ?? controls
          return (
            <ControlsForm
              key={`${current.updated_at}|${current.kill_switch}`}
              controls={current}
              saved={saved}
              onEdit={() => setSaved(false)}
              onSaved={(c) => {
                setOverride(c)
                setSaved(true)
              }}
            />
          )
        }}
      </Await>
    </div>
  )
}
