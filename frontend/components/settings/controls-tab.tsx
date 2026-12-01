"use client"

import { useEffect, useState, type ReactNode } from "react"
import { toast } from "sonner"
import { ConfirmDialog } from "@/components/confirm-dialog"
import { ErrorNote, KV, Loading, Note, Panel, Pill } from "@/components/kit"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Input } from "@/components/ui/input"
import { Label as FieldLabel } from "@/components/ui/label"
import { api, type ApiError } from "@/lib/api"
import { fmtDateTime, money } from "@/lib/format"
import { hrefFor } from "@/lib/router"
import { OWNER_REASON, useRole, useSession } from "@/lib/session"
import { useSystem } from "@/lib/system"
import { haltReason } from "@/lib/tenant-types"
import { useAction, useQuery } from "@/lib/use-api"
import type { Controls, ControlsResponse } from "@/lib/types"
import { cn } from "@/lib/utils"

// Controls: the settings that decide whether anything may run, whether anything may really be sent, and how
// much may be spent, for THIS business. Only an owner can change them (everyone else sees them read-only). The
// platform operator has its own kill switch and can suspend a business; those are shown here but are not
// this page's to change. Every change is recorded in the audit log by the database itself.
// The server validates strictly (real booleans and numbers, no extra fields) and its refusals are shown as
// written.

type Save = (changes: Partial<Controls>) => Promise<Controls | undefined>

function LastChange({ c }: { c: Controls }) {
  return (
    <p className="mt-3 text-xs text-ink50">
      Last change to the controls: {c.updated_by ? `by ${c.updated_by}` : "no person recorded"}
      {c.updated_at ? ` on ${fmtDateTime(c.updated_at)}` : ""}. The server records one last-change for the whole set of
      controls, not one per section.
    </p>
  )
}

function NumberField({
  id,
  label,
  value,
  onChange,
  hint,
  invalid,
  inputMode = "decimal",
}: {
  id: string
  label: string
  value: string
  onChange: (v: string) => void
  hint?: ReactNode
  invalid?: string | null
  inputMode?: "decimal" | "numeric"
}) {
  return (
    <div className="grid gap-1">
      <FieldLabel htmlFor={id}>{label}</FieldLabel>
      <Input id={id} inputMode={inputMode} value={value} onChange={(e) => onChange(e.target.value)} aria-invalid={!!invalid} aria-describedby={`${id}-hint`} />
      <p id={`${id}-hint`} className={cn("text-xs", invalid ? "text-warn" : "text-ink50")} role={invalid ? "alert" : undefined}>
        {invalid ?? hint}
      </p>
    </div>
  )
}

// ------------------------------------------------------------------------------------- (a) kill switch

function KillSwitch({ c, save, busy, error, clear }: { c: Controls; save: Save; busy: boolean; error: ApiError | null; clear: () => void }) {
  const [confirming, setConfirming] = useState(false)
  // The direction the person chose when they opened the dialog. A poll that shows someone else already changed
  // the switch must not flip what this dialog does under their finger.
  const [target, setTarget] = useState(false)
  // This switch is the business's own. Whether work is halted overall (platform switch, suspension) is shown above.
  const on = c.tenant_kill_switch
  const otherHalt = !on && c.kill_switch
  return (
    <Panel tone={on ? "warn" : undefined} title="Your kill switch">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="min-w-0 flex-1">
          <div className={cn("text-2xl font-bold tracking-tight", on ? "text-warn" : "text-ink95")} role="status">
            {on ? "HALTED: your kill switch is ON" : "Your own kill switch is off"}
          </div>
          {otherHalt && (
            <p className="mt-1 text-[13px] font-medium text-warn">
              Work is still halted, but not by this switch. See the notice above.
            </p>
          )}
          <p className="mt-1 max-w-xl text-[13px] text-ink70">
            When your kill switch is ON, nothing runs and nothing is sent for this business: no agent work, no
            alerts and no bids leave the system. Everything already recorded stays as it is, and you can still use
            this screen. It is separate from the platform operator&apos;s switch: turning yours off does not override
            theirs.
          </p>
        </div>
        <Button
          size="lg"
          variant={on ? "outline" : "default"}
          className={cn("min-w-52 font-semibold", !on && "bg-warn text-white hover:bg-warn/90")}
          onClick={() => {
            clear()
            setTarget(!on)
            setConfirming(true)
          }}
        >
          {on ? "Turn your kill switch OFF" : "STOP EVERYTHING (turn ON)"}
        </Button>
      </div>
      <LastChange c={c} />
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={target ? "Turn your kill switch on?" : "Turn your kill switch off?"}
        danger={target}
        confirmDisabled={on === target}
        description={
          on === target ? (
            <p>Your kill switch is already {on ? "on" : "off"}: someone else changed it while this was open. Close this and check the current state.</p>
          ) : !target ? (
            <>
              <p className="font-medium text-ink90">This is what will resume:</p>
              <ul className="list-disc pl-5">
                <li>Agents may run again, within the budgets below (a budget of 0 still means nothing may run). If the platform operator has halted work or this business is suspended, that still applies.</li>
                <li>Ingestion and the background worker carry on.</li>
                <li>Alerts can be delivered again, and bids can be sent again, each still subject to the dry-run setting and to your approvals.</li>
              </ul>
              <p>Nothing is sent for real while dry-run is on.</p>
            </>
          ) : (
            <p>Everything stops at once: no agent runs, no ingestion, and nothing is sent. You can turn it off again here.</p>
          )
        }
        confirmLabel={target ? "Turn it on and stop everything" : "Turn it off and resume"}
        busyLabel="Saving…"
        busy={busy}
        error={error}
        onConfirm={() =>
          void (async () => {
            const r = await save({ kill_switch: target })
            if (r) {
              setConfirming(false)
              toast.success(r.tenant_kill_switch ? "Your kill switch is ON: everything is halted." : "Your kill switch is off.")
            }
          })()
        }
      />
    </Panel>
  )
}

// ------------------------------------------------------------------------------------- (b) dry-run

function DryRun({ c, save, busy, error, clear }: { c: Controls; save: Save; busy: boolean; error: ApiError | null; clear: () => void }) {
  const [confirming, setConfirming] = useState(false)
  const [understood, setUnderstood] = useState(false)
  const [target, setTarget] = useState(false) // the direction chosen when the dialog was opened
  const on = c.dry_run
  return (
    <Panel title="Dry-run" aside={<Pill tone={on ? "ok" : "warn"}>{on ? "ON: rehearsal only" : "OFF: real sends possible"}</Pill>}>
      <p className="text-[13px] text-ink70">
        {on
          ? "Dry-run is ON, which is the safe default. Every send is rehearsed: the message that would have gone out is recorded and nothing is delivered to a buyer or to you."
          : "Dry-run is OFF. Approved bids and alerts can really be sent."}
      </p>
      <div className="mt-3">
        <Button
          variant={on ? "outline" : "default"}
          onClick={() => {
            clear()
            setUnderstood(false)
            setTarget(!on)
            setConfirming(true)
          }}
        >
          {on ? "Turn dry-run OFF…" : "Turn dry-run back ON…"}
        </Button>
      </div>
      <LastChange c={c} />
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={target ? "Turn dry-run on?" : "Turn dry-run off?"}
        danger={!target}
        description={
          on === target ? (
            <p>Dry-run is already {on ? "on" : "off"}: someone else changed it while this was open. Close this and check the current state.</p>
          ) : !target ? (
            <>
              <p className="font-medium text-warn">With dry-run off, approved bids and alerts can really be sent.</p>
              <ul className="list-disc pl-5">
                <li>A bid you give final approval to is emailed to the buyer for real. A sent bid cannot be recalled.</li>
                <li>Alerts are delivered by email and WhatsApp on every ready channel.</li>
                <li>If an unattended-release rule below is set, a bid that meets all of it can go with no person releasing it.</li>
              </ul>
              <p>The kill switch still stops everything.</p>
            </>
          ) : (
            <p>From now on every send is a rehearsal: recorded, but nothing is delivered.</p>
          )
        }
        confirmLabel={target ? "Turn dry-run on" : "Turn dry-run off"}
        busyLabel="Saving…"
        busy={busy}
        error={error}
        confirmDisabled={on === target || (!target && !understood)}
        onConfirm={() =>
          void (async () => {
            const r = await save({ dry_run: target })
            if (r) {
              setConfirming(false)
              toast.success(r.dry_run ? "Dry-run is ON." : "Dry-run is OFF: real sends are possible.")
            }
          })()
        }
      >
        {!target && on !== target && (
          <div className="flex items-start gap-2 rounded-md border border-warn/40 p-3">
            <Checkbox id="dry-understand" checked={understood} onCheckedChange={(v) => setUnderstood(v === true)} className="mt-0.5" />
            <FieldLabel htmlFor="dry-understand" className="text-[13px] font-normal leading-snug text-ink90">
              I understand
              <span className="block text-xs text-ink60">Real bids and real alerts can leave the system once this is off.</span>
            </FieldLabel>
          </div>
        )}
      </ConfirmDialog>
    </Panel>
  )
}

// ------------------------------------------------------------------------------------- (c) budgets

const INT = /^\d+$/

function Budgets({ c, usage, save, busy, error, clear }: { c: Controls; usage: ControlsResponse["usage_today"]; save: Save; busy: boolean; error: ApiError | null; clear: () => void }) {
  const [dayTok, setDayTok] = useState(String(c.daily_token_budget))
  const [bidTok, setBidTok] = useState(String(c.per_bid_token_budget))
  const [daySpend, setDaySpend] = useState(String(c.daily_spend_budget_usd))
  const [bidSpend, setBidSpend] = useState(String(c.per_bid_spend_budget_usd))
  useEffect(() => setDayTok(String(c.daily_token_budget)), [c.daily_token_budget])
  useEffect(() => setBidTok(String(c.per_bid_token_budget)), [c.per_bid_token_budget])
  useEffect(() => setDaySpend(String(c.daily_spend_budget_usd)), [c.daily_spend_budget_usd])
  useEffect(() => setBidSpend(String(c.per_bid_spend_budget_usd)), [c.per_bid_spend_budget_usd])

  const tokProblem = (v: string) => (INT.test(v.trim()) ? null : "Enter a whole number, 0 or more.")
  const usdProblem = (v: string) => (v.trim() !== "" && Number.isFinite(Number(v)) && Number(v) >= 0 ? null : "Enter a number, 0 or more.")
  const problems = [tokProblem(dayTok), tokProblem(bidTok), usdProblem(daySpend), usdProblem(bidSpend)]

  const changes: Partial<Controls> = {}
  if (!problems[0] && Number(dayTok) !== c.daily_token_budget) changes.daily_token_budget = Number(dayTok)
  if (!problems[1] && Number(bidTok) !== c.per_bid_token_budget) changes.per_bid_token_budget = Number(bidTok)
  if (!problems[2] && Number(daySpend) !== c.daily_spend_budget_usd) changes.daily_spend_budget_usd = Number(daySpend)
  if (!problems[3] && Number(bidSpend) !== c.per_bid_spend_budget_usd) changes.per_bid_spend_budget_usd = Number(bidSpend)
  const dirty = Object.keys(changes).length > 0
  const allZero = c.daily_token_budget === 0 && c.per_bid_token_budget === 0 && c.daily_spend_budget_usd === 0 && c.per_bid_spend_budget_usd === 0

  return (
    <Panel title="Budgets">
      <p className="mb-3 text-[13px] text-ink70">
        Limits on what the AI may use. <span className="font-medium text-ink90">0 means nothing may run.</span> A budget
        that is used up stops further model calls until the next day (or until you raise it).
        {allZero && " All four budgets are 0 right now, so no model call can run, including the copilot."}
      </p>
      <form
        className="grid gap-4 sm:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault()
          if (!dirty || busy) return
          clear()
          void (async () => {
            const r = await save(changes)
            if (r) toast.success("Budgets saved.")
          })()
        }}
      >
        <NumberField id="b-day-tok" label="Daily token budget" inputMode="numeric" value={dayTok} onChange={setDayTok} invalid={problems[0]} hint={`Used today: ${usage.tokens.toLocaleString("en-CA")} tokens`} />
        <NumberField id="b-bid-tok" label="Per-bid token budget" inputMode="numeric" value={bidTok} onChange={setBidTok} invalid={problems[1]} hint="Most one bid may use. Per-bid usage is not shown here." />
        <NumberField id="b-day-usd" label="Daily spend budget (USD)" value={daySpend} onChange={setDaySpend} invalid={problems[2]} hint={`Spent today: ${usage.usd.toFixed(2)} USD${usage.unpriced ? " (incomplete: some usage could not be priced)" : ""}`} />
        <NumberField id="b-bid-usd" label="Per-bid spend budget (USD)" value={bidSpend} onChange={setBidSpend} invalid={problems[3]} hint="Most one bid may cost." />
        <div className="flex items-center gap-3 sm:col-span-2">
          <Button type="submit" disabled={!dirty || busy}>
            {busy ? "Saving…" : "Save budgets"}
          </Button>
          {!dirty && <span className="text-xs text-ink50">No unsaved changes</span>}
        </div>
      </form>
      {error && <ErrorNote error={error} className="mt-3" />}
      <LastChange c={c} />
    </Panel>
  )
}

// ------------------------------------------------------------------------------------- (d) unattended release

function Unattended({ c, save, busy, error, clear }: { c: Controls; save: Save; busy: boolean; error: ApiError | null; clear: () => void }) {
  const [cap, setCap] = useState(String(c.unattended_value_cap))
  const [channels, setChannels] = useState<string[]>(c.autonomous_channels)
  useEffect(() => setCap(String(c.unattended_value_cap)), [c.unattended_value_cap])
  const channelKey = c.autonomous_channels.join("|")
  useEffect(() => setChannels(c.autonomous_channels), [channelKey]) // eslint-disable-line react-hooks/exhaustive-deps

  const capProblem = cap.trim() !== "" && Number.isFinite(Number(cap)) && Number(cap) >= 0 ? null : "Enter a dollar amount, 0 or more."
  // `email` is the only channel that exists; anything else the server already holds is shown so it can be removed.
  const options = Array.from(new Set(["email", ...c.autonomous_channels]))
  const sameChannels = [...channels].sort().join("|") === [...c.autonomous_channels].sort().join("|")
  const changes: Partial<Controls> = {}
  if (!capProblem && Number(cap) !== c.unattended_value_cap) changes.unattended_value_cap = Number(cap)
  if (!sameChannels) changes.autonomous_channels = channels
  const dirty = Object.keys(changes).length > 0
  // Saving a rule under which a bid could go with NO person releasing it is the one change here that widens what the
  // system may do by itself, so it is confirmed like the kill switch and dry-run are.
  const [confirmingSave, setConfirmingSave] = useState(false)
  const widens = dirty && channels.includes("email") && !capProblem && Number(cap) > 0
  const doSave = () =>
    void (async () => {
      const r = await save(changes)
      if (r) {
        setConfirmingSave(false)
        toast.success("Unattended release saved.")
      }
    })()

  const checks: [string, boolean][] = [
    ["Nothing is halting work (no kill switch, platform halt or suspension)", !c.kill_switch],
    ["Dry-run is off", !c.dry_run],
    ["The email channel is listed below", c.autonomous_channels.includes("email")],
    ["The value cap is more than 0", c.unattended_value_cap > 0],
  ]
  const open = checks.every(([, ok]) => ok)

  return (
    <Panel title="Unattended release">
      <p className="text-[13px] text-ink70">
        Normally every bid waits for your final approval. Unattended release lets a bid be sent by email with no person releasing
        it, and it happens only when <span className="font-medium text-ink90">all</span> of these hold:
      </p>
      <ul className="mt-2 list-disc space-y-0.5 pl-5 text-[13px] text-ink80">
        <li>the channel (email) is listed here,</li>
        <li>the value cap here is more than 0,</li>
        <li>dry-run is off,</li>
        <li>the bid has a known value, and it is within the cap (an unknown value is never within a cap),</li>
        <li>the buyer address is a federal one (.gc.ca or .canada.ca), and</li>
        <li>the bid is otherwise eligible to be sent by the system.</li>
      </ul>
      <p className="mt-2 text-[13px] text-ink70">
        With the defaults (no channel, cap 0, dry-run on) nothing can go without a person.
      </p>

      <div className="mt-3 rounded-md border border-ink15 p-3" role="status">
        <div className="mb-1 text-xs font-medium text-ink70">Settings checked right now (the last three conditions are checked per bid)</div>
        <ul className="grid gap-0.5 text-[13px]">
          {checks.map(([text, ok]) => (
            <li key={text} className="flex items-center gap-2">
              <Pill tone={ok ? "ok" : "muted"}>{ok ? "yes" : "no"}</Pill>
              <span className="text-ink80">{text}</span>
            </li>
          ))}
        </ul>
        <p className="mt-2 text-[13px] font-medium text-ink90">
          {open
            ? `Settings would allow an eligible bid worth up to ${money(c.unattended_value_cap)} to be sent with no person releasing it.`
            : "With these settings nothing can be sent without a person."}
        </p>
      </div>

      <form
        className="mt-4 grid gap-4 sm:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault()
          if (!dirty || busy) return
          clear()
          if (widens) setConfirmingSave(true)
          else doSave()
        }}
      >
        <NumberField id="u-cap" label="Value cap (CAD)" value={cap} onChange={setCap} invalid={capProblem} hint="The largest bid value that may go unattended. 0 means none." />
        <fieldset className="grid gap-1">
          <legend className="mb-1 text-sm font-medium text-ink90">Channels allowed to go unattended</legend>
          {options.map((o) => (
            <div key={o} className="flex items-center gap-2">
              <Checkbox
                id={`ch-${o}`}
                checked={channels.includes(o)}
                onCheckedChange={(v) => setChannels((cur) => (v === true ? Array.from(new Set([...cur, o])) : cur.filter((x) => x !== o)))}
              />
              <FieldLabel htmlFor={`ch-${o}`} className="text-[13px] font-normal text-ink90">
                {o}
                {o !== "email" && <span className="ml-1 text-xs text-ink50">(not a channel the system has)</span>}
              </FieldLabel>
            </div>
          ))}
          <p className="text-xs text-ink50">Only email exists. None ticked means no unattended release.</p>
        </fieldset>
        <div className="flex items-center gap-3 sm:col-span-2">
          <Button type="submit" disabled={!dirty || busy}>
            {busy ? "Saving…" : "Save unattended release"}
          </Button>
          {!dirty && <span className="text-xs text-ink50">No unsaved changes</span>}
        </div>
      </form>
      {error && !confirmingSave && <ErrorNote error={error} className="mt-3" />}
      <LastChange c={c} />
      <ConfirmDialog
        open={confirmingSave}
        onOpenChange={setConfirmingSave}
        title="Let bids be sent with no person releasing them?"
        danger
        description={
          <>
            <p>
              Saving this allows an eligible email bid worth up to <strong>{money(Number(cap) || 0)}</strong> to be sent with no
              person releasing it, once the kill switch is off, dry-run is off, and the address is a Government of Canada one.
            </p>
            <p>
              {c.kill_switch || c.dry_run
                ? "Right now the kill switch or dry-run is stopping it, so nothing can go. This is the rule that would apply once they are off."
                : "Dry-run and the kill switch are BOTH off right now, so this takes effect immediately."}
            </p>
          </>
        }
        confirmLabel="Save this rule"
        busyLabel="Saving…"
        busy={busy}
        error={error}
        onConfirm={doSave}
      />
    </Panel>
  )
}

// ------------------------------------------------------------------------------------- page

function useSaveAction() {
  return useAction(async (changes: Partial<Controls>) => (await api.put<{ controls: Controls }>("/controls", changes)).controls)
}

export function ControlsTab() {
  const system = useSystem()
  const { user, tenant } = useSession()
  const { isOwner } = useRole()
  const q = useQuery(() => api.get<ControlsResponse>("/controls"), [], { pollMs: 15_000 })

  // One action per section so a refusal shows under the section that was saved and nowhere else.
  const kill = useSaveAction()
  const dry = useSaveAction()
  const budgets = useSaveAction()
  const unattended = useSaveAction()

  const after = async (r: Controls | undefined) => {
    if (r) await Promise.all([q.reload(), system.reload()])
    return r
  }
  const saver = (a: ReturnType<typeof useSaveAction>): Save => async (changes) => after(await a.run(changes))

  const c = q.data?.controls
  const halt = c ? haltReason(c) : null

  return (
    <div className="space-y-5">
      {q.loading && <Loading label="Loading the controls" />}
      {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} />}
      {c && halt && (
        <Note tone="warn" className="font-medium">
          {halt}
          {!c.tenant_kill_switch && (c.platform_kill_switch || c.tenant_suspended) && (
            <span className="mt-1 block font-normal">
              Your own kill switch below is separate and is off. Only the platform operator can lift this.
            </span>
          )}
          {c.tenant_kill_switch && (c.platform_kill_switch || c.tenant_suspended) && (
            <span className="mt-1 block font-normal">Your own kill switch below is also on; both would have to be off for work to resume.</span>
          )}
        </Note>
      )}
      {c && !isOwner && (
        <Note tone="muted">
          {OWNER_REASON} You can see the controls here but not change them.
        </Note>
      )}
      {q.data && c && (
        // A disabled fieldset disables every button and field inside it: a person who is not an owner cannot even try.
        <fieldset disabled={!isOwner} className="m-0 min-w-0 space-y-5 border-0 p-0">
          <legend className="sr-only">System controls</legend>
          <KillSwitch c={c} save={saver(kill)} busy={kill.busy} error={kill.error} clear={kill.clear} />
          <DryRun c={c} save={saver(dry)} busy={dry.busy} error={dry.error} clear={dry.clear} />
          <Budgets c={c} usage={q.data.usage_today} save={saver(budgets)} busy={budgets.busy} error={budgets.error} clear={budgets.clear} />
          <Unattended c={c} save={saver(unattended)} busy={unattended.busy} error={unattended.error} clear={unattended.clear} />
        </fieldset>
      )}

      <Panel title="You and the record">
        <dl>
          <KV k="Business">{tenant?.name ?? "—"}</KV>
          <KV k="Signed in as">{user?.email ?? "—"}</KV>
          <KV k="Role">{user?.role ?? "—"}</KV>
        </dl>
        <p className="mt-2 text-[13px] text-ink70">
          Every change to these controls is written to the audit log by the database itself, with who made it.{" "}
          <a href={hrefFor("activity", [], { type: "control_change" })} className="text-accent hover:underline">
            See the control changes in the audit log
          </a>
          .
        </p>
      </Panel>
    </div>
  )
}
