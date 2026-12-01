"use client"

import { useState } from "react"
import { toast } from "sonner"
import { ConfirmDialog } from "@/components/confirm-dialog"
import { EmptyState, ErrorNote, Loading, Note, PageHeader, Panel, Pill } from "@/components/kit"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label as FieldLabel } from "@/components/ui/label"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Textarea } from "@/components/ui/textarea"
import { api } from "@/lib/api"
import { fmtDate, fmtDateTime, money, words } from "@/lib/format"
import { useAction, useQuery } from "@/lib/use-api"
import type { KbFact, KbRate } from "@/lib/types"
import { cn } from "@/lib/utils"
import { OWNER_REASON, useRole, VIEWER_REASON } from "@/lib/session"

// Company facts: the only things a draft may state about the company. The knowledge base starts empty on
// purpose and only a person can fill it. A record is usable by a draft only when it is active, verified by a
// person, has a source, and has not expired. This page shows that state in words and nothing else.

const KINDS = [
  "certification",
  "registration",
  "status",
  "personnel",
  "past_performance",
  "capability",
  "insurance",
  "corporate",
] as const
const UNITS = ["hour", "day", "month", "unit", "fixed"] as const

const SELECT_CLASS =
  "h-9 w-full rounded-md border border-ink15 bg-ink10 px-2 text-sm text-ink90 outline-none focus-visible:ring-2 focus-visible:ring-accent/50"

function todayIso(): string {
  return new Date().toISOString().slice(0, 10)
}

interface Loaded<T> {
  all: T[]
  usable: Set<string>
}

async function loadFacts(): Promise<Loaded<KbFact>> {
  const [all, usable] = await Promise.all([
    api.get<{ facts: KbFact[] }>("/kb/facts"),
    api.get<{ facts: KbFact[] }>("/kb/facts", { usable: true }),
  ])
  return { all: all.facts, usable: new Set(usable.facts.map((f) => f.id)) }
}

async function loadRates(): Promise<Loaded<KbRate>> {
  const [all, usable] = await Promise.all([
    api.get<{ rates: KbRate[] }>("/kb/rates"),
    api.get<{ rates: KbRate[] }>("/kb/rates", { usable: true }),
  ])
  return { all: all.rates, usable: new Set(usable.rates.map((r) => r.id)) }
}

/** The state of a record in words. "Usable" comes from the server's own list of usable records. */
function stateOf(r: { verified: boolean; expires_at: string | null }, usable: boolean): { text: string; tone: "ok" | "warn" | "muted" | "accent" } {
  if (!r.verified) return { text: "Unverified: not usable", tone: "muted" }
  if (usable) {
    return r.expires_at
      ? { text: `Verified until ${fmtDate(r.expires_at)}`, tone: "ok" }
      : { text: "Verified, no expiry", tone: "ok" }
  }
  if (r.expires_at && r.expires_at < todayIso()) return { text: `Expired ${fmtDate(r.expires_at)}: not usable`, tone: "warn" }
  return { text: "Verified but not usable (the server does not count it)", tone: "warn" }
}

function StatePill({ rec, usable }: { rec: { verified: boolean; expires_at: string | null }; usable: boolean }) {
  const s = stateOf(rec, usable)
  return <Pill tone={s.tone}>{s.text}</Pill>
}

// ------------------------------------------------------------------------------------------- checklist

function recName(f: KbFact): string {
  return (f.key ?? f.title).trim().toLowerCase()
}

interface Item {
  label: string
  done: boolean
  detail: string
}

function buildChecklist(facts: Loaded<KbFact>, rates: Loaded<KbRate>): Item[] {
  const usableFacts = facts.all.filter((f) => facts.usable.has(f.id))
  const notYet = (match: (f: KbFact) => boolean) => {
    const n = facts.all.filter((f) => match(f) && !facts.usable.has(f.id)).length
    return n ? ` ${n} entered but not usable yet (unverified or expired).` : ""
  }
  const isName = (f: KbFact) => f.kind === "corporate" && recName(f) === "legal_name"
  const isIndigenous = (f: KbFact) => f.kind === "status" && recName(f) === "indigenous_business"
  const isComplete = (f: KbFact) => f.kind === "status" && recName(f) === "certifications_complete"

  const name = usableFacts.find((f) => isName(f) && typeof f.data?.value === "string" && (f.data.value as string).trim())
  const indigenous = usableFacts.find((f) => isIndigenous(f) && typeof f.data?.value === "boolean")
  const complete = usableFacts.find((f) => isComplete(f) && f.data?.value === true)
  const certs = usableFacts.filter((f) => f.kind === "certification")
  const people = usableFacts.filter((f) => f.kind === "personnel")
  const projects = usableFacts.filter((f) => f.kind === "past_performance")
  const usableRates = rates.all.filter((r) => rates.usable.has(r.id))
  const unverifiedRates = rates.all.length - usableRates.length

  return [
    {
      label: "Legal name",
      done: !!name,
      detail: name
        ? `Verified: ${String(name.data.value)}`
        : `A verified corporate fact with key legal_name and the exact legal name. Without it no package can be built.${notYet(isName)}`,
    },
    {
      label: "Each certification the company holds",
      done: certs.length > 0,
      detail: certs.length
        ? `${certs.length} verified: ${certs.map((c) => c.title).join(", ")}. One record per certification actually held.`
        : `Add one certification record for each certification actually held, and verify it with its certificate number.${notYet((f) => f.kind === "certification")}`,
    },
    {
      label: "Indigenous-business status (yes or no)",
      done: !!indigenous,
      detail: indigenous
        ? `Verified: ${indigenous.data.value === true ? "yes" : "no"}`
        : `A verified status record with key indigenous_business and a yes / no value.${notYet(isIndigenous)}`,
    },
    {
      label: "Certifications list is complete",
      done: !!complete,
      detail: complete
        ? "Verified: the certifications listed are all the company holds."
        : `A verified status record with key certifications_complete set to yes. Until then a missing certification means "not known", never "not held".${notYet(isComplete)}`,
    },
    {
      label: "Key personnel",
      done: people.length > 0,
      detail: people.length
        ? `${people.length} verified: ${people.map((p) => p.title).join(", ")}`
        : `At least one verified personnel record.${notYet((f) => f.kind === "personnel")}`,
    },
    {
      label: "Past projects",
      done: projects.length > 0,
      detail: projects.length
        ? `${projects.length} verified: ${projects.map((p) => p.title).join(", ")}`
        : `At least one verified past performance record.${notYet((f) => f.kind === "past_performance")}`,
    },
    {
      label: "Rates",
      done: usableRates.length > 0,
      detail: usableRates.length
        ? `${usableRates.length} verified, unexpired rate${usableRates.length === 1 ? "" : "s"}.${unverifiedRates ? ` ${unverifiedRates} more not usable yet.` : ""}`
        : `At least one verified, unexpired rate. Without one no bid can be priced.${unverifiedRates ? ` ${unverifiedRates} entered but not usable yet.` : ""}`,
    },
  ]
}

function Checklist({ items }: { items: Item[] }) {
  const done = items.filter((i) => i.done).length
  const all = done === items.length
  return (
    <Panel
      tone={all ? undefined : "accent"}
      title="What is needed before a first draft is possible"
      aside={<span aria-live="polite">{done} of {items.length} in place</span>}
    >
      <p className="mb-3 text-[13px] text-ink70">
        An item is ticked only when a matching record exists that a person verified, with a source, and that has not
        expired. Entered-but-unverified records do not count.
      </p>
      <ul className="divide-y divide-ink15">
        {items.map((i) => (
          <li key={i.label} className="flex items-start gap-3 py-2">
            <span
              aria-hidden
              className={cn(
                "mt-0.5 flex size-4 shrink-0 items-center justify-center rounded border text-[11px] leading-none",
                i.done ? "border-ok/50 bg-ok/10 text-ok" : "border-ink30 text-transparent",
              )}
            >
              ✓
            </span>
            <div className="min-w-0 flex-1">
              <div className="text-[13px] font-medium text-ink90">
                {i.label} <span className="font-normal text-ink60">({i.done ? "in place" : "missing"})</span>
              </div>
              <div className="text-xs text-ink60">{i.detail}</div>
            </div>
          </li>
        ))}
      </ul>
      <p className="mt-3 text-xs text-ink50">
        The sample company data (&quot;Myra AI Inc.&quot;) from the earlier prototype is not in this system. Every record
        below was entered by a named person; nothing is pre-filled.
      </p>
    </Panel>
  )
}

// ------------------------------------------------------------------------------------------- shared dialogs

type Subject = "fact" | "rate"

function RowActions({
  subject,
  rec,
  usable,
  onChanged,
  onRetired,
  describe,
  editor,
}: {
  subject: Subject
  rec: KbFact | KbRate
  usable: boolean
  onChanged: () => Promise<void>
  onRetired?: (r: KbFact) => void
  describe: string
  editor: (close: () => void) => React.ReactNode
}) {
  const [mode, setMode] = useState<null | "edit" | "verify" | "unverify" | "retire">(null)
  const [source, setSource] = useState("")
  const [expires, setExpires] = useState("")
  const [reason, setReason] = useState("")
  const base = `/kb/${subject}s/${rec.id}`
  const { canWork, isOwner } = useRole()
  const act = useAction(async (suffix: string, body?: unknown) => api.post<KbFact>(`${base}/${suffix}`, body))

  const open = (m: typeof mode) => {
    act.clear()
    setSource(rec.source ?? "")
    setExpires(rec.expires_at ?? "")
    setReason("")
    setMode(m)
  }
  const close = () => setMode(null)
  const done = async (message: string) => {
    toast.success(message)
    close()
    await onChanged()
  }

  return (
    <div className="flex flex-wrap justify-end gap-1">
      <Button size="sm" variant="outline" disabled={!canWork} title={canWork ? undefined : VIEWER_REASON} onClick={() => open("edit")} aria-label={`Edit ${describe}`}>
        Edit
      </Button>
      {rec.verified ? (
        <Button size="sm" variant="outline" disabled={!isOwner} title={isOwner ? undefined : OWNER_REASON} onClick={() => open("unverify")} aria-label={`Withdraw verification of ${describe}`}>
          Unverify
        </Button>
      ) : (
        <Button size="sm" disabled={!isOwner} title={isOwner ? undefined : OWNER_REASON} onClick={() => open("verify")} aria-label={`Verify ${describe}`}>
          Verify
        </Button>
      )}
      <Button size="sm" variant="ghost" disabled={!isOwner} title={isOwner ? undefined : OWNER_REASON} onClick={() => open("retire")} aria-label={`Retire ${describe}`}>
        Retire
      </Button>

      {mode === "edit" && editor(close)}

      <ConfirmDialog
        open={mode === "verify"}
        onOpenChange={(o) => !o && close()}
        title={`Verify this ${subject}`}
        description={
          <>
            <p className="font-medium text-ink90">You are stating this is true, with this evidence.</p>
            <p>
              Drafts and packages will rely on <span className="font-medium">{describe}</span> as a checked fact. Your
              name and the time are recorded with it. Where did you check it?
            </p>
          </>
        }
        confirmLabel="I am stating this is true"
        busyLabel="Verifying…"
        busy={act.busy}
        error={act.error}
        confirmDisabled={source.trim().length < 3}
        onConfirm={() =>
          void (async () => {
            const body: { source: string; expires_at?: string } = { source: source.trim() }
            if (expires) body.expires_at = expires
            const r = await act.run("verify", body)
            if (r) await done("Verified.")
          })()
        }
      >
        <div className="grid gap-3">
          <div className="grid gap-1">
            <FieldLabel htmlFor={`v-src-${rec.id}`}>Source (required, e.g. a certificate number or where you checked it)</FieldLabel>
            <Input id={`v-src-${rec.id}`} value={source} onChange={(e) => setSource(e.target.value)} maxLength={1000} />
          </div>
          <div className="grid gap-1">
            <FieldLabel htmlFor={`v-exp-${rec.id}`}>Expires on (optional; after this date it stops counting)</FieldLabel>
            <Input id={`v-exp-${rec.id}`} type="date" min={todayIso()} value={expires} onChange={(e) => setExpires(e.target.value)} />
          </div>
        </div>
      </ConfirmDialog>

      <ConfirmDialog
        open={mode === "unverify"}
        onOpenChange={(o) => !o && close()}
        title={`Withdraw verification of this ${subject}`}
        description={
          <p>
            <span className="font-medium">{describe}</span> will stop being usable by drafts, packages and the hard-stop check
            until someone verifies it again. Existing drafts that cite it will be flagged as relying on something that changed.
          </p>
        }
        confirmLabel="Withdraw verification"
        busyLabel="Saving…"
        busy={act.busy}
        error={act.error}
        confirmDisabled={reason.trim().length < 3}
        onConfirm={() =>
          void (async () => {
            const r = await act.run("unverify", { reason: reason.trim() })
            if (r) await done("Verification withdrawn.")
          })()
        }
      >
        <div className="grid gap-1">
          <FieldLabel htmlFor={`u-why-${rec.id}`}>Why? (kept on the record)</FieldLabel>
          <Input id={`u-why-${rec.id}`} value={reason} onChange={(e) => setReason(e.target.value)} maxLength={1000} />
        </div>
      </ConfirmDialog>

      <ConfirmDialog
        open={mode === "retire"}
        onOpenChange={(o) => !o && close()}
        title={`Retire this ${subject}`}
        danger
        description={
          <>
            <p>
              <span className="font-medium">{describe}</span> will no longer be usable and will disappear from this list.
            </p>
            {subject === "fact" ? (
              <p>
                You can restore it from the &quot;Retired in this session&quot; strip until you leave this page. A restored
                fact is NOT verified again: a person must verify it.
              </p>
            ) : (
              <p>
                The server has no way to restore a retired rate. To use that rate again you would enter and verify it
                as a new one.
              </p>
            )}
          </>
        }
        confirmLabel="Retire"
        busyLabel="Retiring…"
        busy={act.busy}
        error={act.error}
        onConfirm={() =>
          void (async () => {
            const r = await act.run("retire")
            if (r) {
              if (subject === "fact") onRetired?.(r)
              await done("Retired.")
            }
          })()
        }
      />
    </div>
  )
}

function FormShell({
  title,
  description,
  onClose,
  onSubmit,
  canSave,
  busy,
  error,
  saveLabel,
  children,
}: {
  title: string
  description: React.ReactNode
  onClose: () => void
  onSubmit: () => void
  canSave: boolean
  busy: boolean
  error: Error | null
  saveLabel: string
  children: React.ReactNode
}) {
  return (
    <Dialog open onOpenChange={(o) => !o && !busy && onClose()}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-xl">
        <form
          className="grid gap-3"
          onSubmit={(e) => {
            e.preventDefault()
            if (canSave && !busy) onSubmit()
          }}
        >
          <DialogHeader>
            <DialogTitle>{title}</DialogTitle>
            <DialogDescription asChild>
              <div className="text-[13px] text-ink70">{description}</div>
            </DialogDescription>
          </DialogHeader>
          {children}
          {error && <ErrorNote error={error} />}
          <DialogFooter>
            <Button type="button" variant="ghost" disabled={busy} onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={!canSave || busy}>
              {busy ? "Saving…" : saveLabel}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function Field({ id, label, hint, children }: { id: string; label: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="grid gap-1">
      <FieldLabel htmlFor={id}>{label}</FieldLabel>
      {children}
      {hint && <p className="text-xs text-ink50">{hint}</p>}
    </div>
  )
}

// ------------------------------------------------------------------------------------------- facts

const PRESETS: { id: string; label: string; kind: (typeof KINDS)[number]; key: string; title: string }[] = [
  { id: "legal", label: "Legal name", kind: "corporate", key: "legal_name", title: "Legal name" },
  { id: "indigenous", label: "Indigenous-business status", kind: "status", key: "indigenous_business", title: "Indigenous business status" },
  { id: "complete", label: "Certifications list is complete", kind: "status", key: "certifications_complete", title: "Certifications list is complete" },
]

type Guided = "name" | "bool" | null

function guidedMode(kind: string, key: string): Guided {
  const k = key.trim().toLowerCase()
  if (kind === "corporate" && k === "legal_name") return "name"
  if (kind === "status" && (k === "indigenous_business" || k === "certifications_complete")) return "bool"
  return null
}

function FactDialog({
  existing,
  preset,
  onClose,
  onSaved,
}: {
  existing?: KbFact
  preset?: (typeof PRESETS)[number]
  onClose: () => void
  onSaved: () => Promise<void>
}) {
  const [kind, setKind] = useState<string>(existing?.kind ?? preset?.kind ?? "certification")
  const [title, setTitle] = useState(existing?.title ?? preset?.title ?? "")
  const [statement, setStatement] = useState(existing?.statement ?? "")
  const [key, setKey] = useState(existing?.key ?? preset?.key ?? "")
  const [source, setSource] = useState(existing?.source ?? "")
  const [expires, setExpires] = useState(existing?.expires_at ?? "")
  const [nameValue, setNameValue] = useState(typeof existing?.data?.value === "string" ? (existing.data.value as string) : "")
  const [boolValue, setBoolValue] = useState<string>(typeof existing?.data?.value === "boolean" ? String(existing.data.value) : "")
  const [json, setJson] = useState(JSON.stringify(existing?.data ?? {}, null, 2))
  const mode = guidedMode(kind, key)

  // What would be sent as `data`, or why it cannot be sent yet.
  let data: Record<string, unknown> | null = null
  let dataProblem: string | null = null
  if (mode === "name") {
    if (nameValue.trim()) data = { value: nameValue.trim() }
    else dataProblem = "Enter the exact legal name."
  } else if (mode === "bool") {
    if (boolValue === "true" || boolValue === "false") data = { value: boolValue === "true" }
    else dataProblem = "Choose yes or no."
  } else {
    try {
      const parsed: unknown = json.trim() ? JSON.parse(json) : {}
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) data = parsed as Record<string, unknown>
      else dataProblem = "The data must be a JSON object, like {\"value\": \"…\"}."
    } catch (e) {
      dataProblem = `The data is not valid JSON: ${e instanceof Error ? e.message : "cannot parse"}`
    }
  }

  const cleanKey = key.trim().toLowerCase()
  const changes: Record<string, unknown> = {}
  if (existing) {
    if (kind !== existing.kind) changes.kind = kind
    if (title.trim() !== existing.title) changes.title = title.trim()
    if (statement.trim() !== existing.statement) changes.statement = statement.trim()
    if (cleanKey !== (existing.key ?? "")) changes.key = cleanKey || null
    if (source.trim() !== (existing.source ?? "")) changes.source = source.trim() || null
    if (expires !== (existing.expires_at ?? "")) changes.expires_at = expires || null
    if (data && JSON.stringify(data) !== JSON.stringify(existing.data ?? {})) changes.data = data
  }

  const save = useAction(async () => {
    if (existing) return api.put<KbFact>(`/kb/facts/${existing.id}`, changes)
    const body: Record<string, unknown> = { kind, title: title.trim(), statement: statement.trim(), data }
    if (cleanKey) body.key = cleanKey
    if (source.trim()) body.source = source.trim()
    if (expires) body.expires_at = expires
    return api.post<KbFact>("/kb/facts", body)
  })

  const valid = !!title.trim() && !!statement.trim() && !dataProblem
  const canSave = valid && (!existing || Object.keys(changes).length > 0)

  return (
    <FormShell
      title={existing ? "Edit this fact" : "Add a company fact"}
      description={
        existing ? (
          existing.verified ? (
            <p className="font-medium text-warn">
              This fact is verified. Changing what it says un-verifies it: a person must verify it again before any draft can
              use it.
            </p>
          ) : (
            <p>Changing a fact does not verify it. Verify it separately, with its source.</p>
          )
        ) : (
          <p>A new fact starts UNVERIFIED and is not used by any draft until you verify it with evidence.</p>
        )
      }
      onClose={onClose}
      canSave={canSave}
      busy={save.busy}
      error={save.error}
      saveLabel={existing ? "Save changes" : "Add fact"}
      onSubmit={() =>
        void (async () => {
          const r = await save.run()
          if (r) {
            toast.success(existing ? "Saved." : "Added (unverified).")
            await onSaved()
            onClose()
          }
        })()
      }
    >
      <Field id="f-kind" label="Kind">
        <select id="f-kind" className={SELECT_CLASS} value={kind} onChange={(e) => setKind(e.target.value)}>
          {KINDS.map((k) => (
            <option key={k} value={k}>
              {words(k)}
            </option>
          ))}
        </select>
      </Field>
      <Field id="f-key" label="Key (optional)" hint="A short stable name, e.g. legal_name, indigenous_business, certifications_complete, iso_9001. Lower-cased when saved.">
        <Input id="f-key" value={key} onChange={(e) => setKey(e.target.value)} maxLength={120} />
      </Field>
      <Field id="f-title" label="Title">
        <Input id="f-title" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={300} required />
      </Field>
      <Field id="f-statement" label="Statement (what drafts may say, exactly)">
        <Textarea id="f-statement" rows={3} value={statement} onChange={(e) => setStatement(e.target.value)} maxLength={2000} required />
      </Field>

      {mode === "name" && (
        <Field id="f-name" label="Exact legal name" hint="Stored as data {value: the name}. It is printed on bid packages, so type it exactly as registered.">
          <Input id="f-name" value={nameValue} onChange={(e) => setNameValue(e.target.value)} />
        </Field>
      )}
      {mode === "bool" && (
        <Field id="f-bool" label={cleanKey === "indigenous_business" ? "Is the company an Indigenous business?" : "Is the list of certifications complete?"} hint="Stored as data {value: true or false}.">
          <select id="f-bool" className={SELECT_CLASS} value={boolValue} onChange={(e) => setBoolValue(e.target.value)}>
            <option value="">Choose…</option>
            <option value="true">Yes</option>
            <option value="false">No</option>
          </select>
        </Field>
      )}
      {mode === null && (
        <Field id="f-json" label="Data (JSON object, optional)" hint="Structured detail such as certificate numbers. Leave {} if none.">
          <Textarea id="f-json" rows={4} className="font-mono text-xs" value={json} onChange={(e) => setJson(e.target.value)} spellCheck={false} />
        </Field>
      )}
      {dataProblem && (
        <p role="alert" className="text-xs text-warn">
          {dataProblem}
        </p>
      )}

      <Field id="f-source" label="Source (optional here; required to verify)" hint="Where this can be checked, e.g. a certificate number.">
        <Input id="f-source" value={source} onChange={(e) => setSource(e.target.value)} maxLength={1000} />
      </Field>
      <Field id="f-exp" label="Expires on (optional)">
        <Input id="f-exp" type="date" value={expires} onChange={(e) => setExpires(e.target.value)} />
      </Field>
    </FormShell>
  )
}

function FactsSection({ q }: { q: ReturnType<typeof useQuery<Loaded<KbFact>>> }) {
  const [kindFilter, setKindFilter] = useState("")
  const [adding, setAdding] = useState<null | { preset?: (typeof PRESETS)[number] }>(null)
  const [retired, setRetired] = useState<KbFact[]>([])
  const restore = useAction(async (id: string) => api.post<KbFact>(`/kb/facts/${id}/restore`))
  const { canWork, isOwner } = useRole()

  if (q.loading) return <Loading label="Loading company facts" />
  if (q.error && !q.data) return <ErrorNote error={q.error} onRetry={() => void q.reload()} />
  const data = q.data!
  const shown = data.all.filter((f) => !kindFilter || f.kind === kindFilter)

  return (
    <div className="space-y-3">
      {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} />}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="grid gap-1">
          <FieldLabel htmlFor="kind-filter" className="text-xs text-ink60">
            Show kind
          </FieldLabel>
          <select id="kind-filter" className={cn(SELECT_CLASS, "w-48")} value={kindFilter} onChange={(e) => setKindFilter(e.target.value)}>
            <option value="">All kinds</option>
            {KINDS.map((k) => (
              <option key={k} value={k}>
                {words(k)}
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {PRESETS.map((p) => (
            <Button key={p.id} size="sm" variant="outline" disabled={!canWork} title={canWork ? undefined : VIEWER_REASON} onClick={() => setAdding({ preset: p })}>
              Add: {p.label}
            </Button>
          ))}
          <Button size="sm" disabled={!canWork} title={canWork ? undefined : VIEWER_REASON} onClick={() => setAdding({})}>
            Add a fact
          </Button>
        </div>
      </div>

      {data.all.length === 0 ? (
        <Panel>
          <EmptyState title="No company facts have been entered">
            The knowledge base is empty on purpose. Drafts may state only facts you add here and verify with a source.
          </EmptyState>
        </Panel>
      ) : shown.length === 0 ? (
        <Panel>
          <EmptyState title="No facts of this kind">Choose another kind, or add one.</EmptyState>
        </Panel>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-ink15 bg-card">
          <table className="w-full text-left text-[13px]">
            <caption className="sr-only">Company facts with their verification state</caption>
            <thead className="border-b border-ink15 text-xs text-ink60">
              <tr>
                <th scope="col" className="px-3 py-2 font-medium">Fact</th>
                <th scope="col" className="px-3 py-2 font-medium">Statement</th>
                <th scope="col" className="px-3 py-2 font-medium">State</th>
                <th scope="col" className="px-3 py-2 font-medium">Source and who verified</th>
                <th scope="col" className="px-3 py-2 text-right font-medium">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-ink15">
              {shown.map((f) => (
                <tr key={f.id} className="align-top">
                  <td className="max-w-56 px-3 py-2.5">
                    <div className="text-xs text-ink60">{words(f.kind)}</div>
                    <div className="font-medium text-ink95">{f.title}</div>
                    <div className="font-mono text-[11px] text-ink50">{f.key ?? "no key"}</div>
                  </td>
                  <td className="max-w-sm px-3 py-2.5 text-ink80">
                    <p className="whitespace-pre-wrap">{f.statement}</p>
                    {f.data && Object.keys(f.data).length > 0 && (
                      <details className="mt-1">
                        <summary className="cursor-pointer text-xs text-ink60">Data</summary>
                        <pre className="mt-1 max-h-40 overflow-auto whitespace-pre-wrap rounded bg-ink10 p-2 font-mono text-[11px] text-ink80">
                          {JSON.stringify(f.data, null, 2)}
                        </pre>
                      </details>
                    )}
                  </td>
                  <td className="px-3 py-2.5">
                    <StatePill rec={f} usable={data.usable.has(f.id)} />
                  </td>
                  <td className="max-w-56 px-3 py-2.5 text-xs text-ink70">
                    <div className="whitespace-pre-wrap">{f.source ?? "no source"}</div>
                    <div className="mt-0.5 text-ink50">
                      {f.verified ? `verified by ${f.verified_by ?? "unknown"} on ${fmtDateTime(f.verified_at)}` : `entered by ${f.created_by}`}
                    </div>
                  </td>
                  <td className="px-3 py-2.5">
                    <RowActions
                      subject="fact"
                      rec={f}
                      usable={data.usable.has(f.id)}
                      describe={`"${f.title}"`}
                      onChanged={q.reload}
                      onRetired={(r) => setRetired((list) => [r, ...list.filter((x) => x.id !== r.id)])}
                      editor={(close) => <FactDialog existing={f} onClose={close} onSaved={q.reload} />}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {retired.length > 0 && (
        <Panel title="Retired in this session">
          <p className="mb-2 text-xs text-ink60">
            Retired facts do not appear in the list above. A restored fact is not verified again: a person must verify it.
          </p>
          {restore.error && <ErrorNote error={restore.error} className="mb-2" />}
          <ul className="divide-y divide-ink15">
            {retired.map((r) => (
              <li key={r.id} className="flex items-center justify-between gap-3 py-2 text-[13px]">
                <span className="text-ink80">
                  {r.title} <span className="text-xs text-ink50">({words(r.kind)})</span>
                </span>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={restore.busy || !isOwner}
                  title={isOwner ? undefined : OWNER_REASON}
                  onClick={() =>
                    void (async () => {
                      const ok = await restore.run(r.id)
                      if (ok) {
                        setRetired((list) => list.filter((x) => x.id !== r.id))
                        toast.success("Restored (unverified).")
                        await q.reload()
                      }
                    })()
                  }
                >
                  {restore.busy ? "Restoring…" : "Restore"}
                </Button>
              </li>
            ))}
          </ul>
        </Panel>
      )}

      {adding && <FactDialog preset={adding.preset} onClose={() => setAdding(null)} onSaved={q.reload} />}
    </div>
  )
}

// ------------------------------------------------------------------------------------------- rates

function RateDialog({ existing, onClose, onSaved }: { existing?: KbRate; onClose: () => void; onSaved: () => Promise<void> }) {
  const [role, setRole] = useState(existing?.role ?? "")
  const [unit, setUnit] = useState<string>(existing?.unit ?? "day")
  const [rate, setRate] = useState(existing ? String(existing.rate) : "")
  const [source, setSource] = useState(existing?.source ?? "")
  const [expires, setExpires] = useState(existing?.expires_at ?? "")

  const n = Number(rate)
  const rateOk = rate.trim() !== "" && Number.isFinite(n) && n > 0 && n <= 1_000_000
  const changes: Record<string, unknown> = {}
  if (existing) {
    if (role.trim() !== existing.role) changes.role = role.trim()
    if (unit !== existing.unit) changes.unit = unit
    if (rateOk && n !== Number(existing.rate)) changes.rate = n
    if (source.trim() !== (existing.source ?? "")) changes.source = source.trim() || null
    if (expires !== (existing.expires_at ?? "")) changes.expires_at = expires || null
  }

  const save = useAction(async () => {
    if (existing) return api.put<KbRate>(`/kb/rates/${existing.id}`, changes)
    const body: Record<string, unknown> = { role: role.trim(), unit, rate: n }
    if (source.trim()) body.source = source.trim()
    if (expires) body.expires_at = expires
    return api.post<KbRate>("/kb/rates", body)
  })

  const valid = !!role.trim() && rateOk
  const canSave = valid && (!existing || Object.keys(changes).length > 0)

  return (
    <FormShell
      title={existing ? "Edit this rate" : "Add a rate"}
      description={
        existing?.verified ? (
          <p className="font-medium text-warn">This rate is verified. Changing it un-verifies it: a person must verify it again before it can be used in a price.</p>
        ) : (
          <p>A new rate starts UNVERIFIED and cannot be used in a price until you verify it with a source. All rates are in Canadian dollars (CAD).</p>
        )
      }
      onClose={onClose}
      canSave={canSave}
      busy={save.busy}
      error={save.error}
      saveLabel={existing ? "Save changes" : "Add rate"}
      onSubmit={() =>
        void (async () => {
          const r = await save.run()
          if (r) {
            toast.success(existing ? "Saved." : "Added (unverified).")
            await onSaved()
            onClose()
          }
        })()
      }
    >
      <Field id="r-role" label="Role">
        <Input id="r-role" value={role} onChange={(e) => setRole(e.target.value)} maxLength={200} required />
      </Field>
      <div className="grid grid-cols-2 gap-3">
        <Field id="r-unit" label="Unit">
          <select id="r-unit" className={SELECT_CLASS} value={unit} onChange={(e) => setUnit(e.target.value)}>
            {UNITS.map((u) => (
              <option key={u} value={u}>
                {u}
              </option>
            ))}
          </select>
        </Field>
        <Field id="r-rate" label="Rate (CAD, more than 0)">
          <Input id="r-rate" inputMode="decimal" value={rate} onChange={(e) => setRate(e.target.value)} />
        </Field>
      </div>
      {rate.trim() !== "" && !rateOk && (
        <p role="alert" className="text-xs text-warn">
          The rate must be a number greater than 0 and at most 1,000,000.
        </p>
      )}
      <Field id="r-source" label="Source (optional here; required to verify)" hint="Where this rate was approved, e.g. a rate sheet reference.">
        <Input id="r-source" value={source} onChange={(e) => setSource(e.target.value)} maxLength={1000} />
      </Field>
      <Field id="r-exp" label="Expires on (optional)">
        <Input id="r-exp" type="date" value={expires} onChange={(e) => setExpires(e.target.value)} />
      </Field>
    </FormShell>
  )
}

function RatesSection({ q }: { q: ReturnType<typeof useQuery<Loaded<KbRate>>> }) {
  const [adding, setAdding] = useState(false)
  const { canWork } = useRole()
  if (q.loading) return <Loading label="Loading rates" />
  if (q.error && !q.data) return <ErrorNote error={q.error} onRetry={() => void q.reload()} />
  const data = q.data!
  return (
    <div className="space-y-3">
      <Note tone="accent">
        The pricing path uses ONLY verified, unexpired rates. A role with no usable rate has no price: the system will not
        guess one, and a bid that needs it is blocked until you add and verify the rate.
      </Note>
      {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} />}
      <div className="flex justify-end">
        <Button size="sm" disabled={!canWork} title={canWork ? undefined : VIEWER_REASON} onClick={() => setAdding(true)}>
          Add a rate
        </Button>
      </div>
      {data.all.length === 0 ? (
        <Panel>
          <EmptyState title="No rates have been entered">Without a verified rate no bid can be priced.</EmptyState>
        </Panel>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-ink15 bg-card">
          <table className="w-full text-left text-[13px]">
            <caption className="sr-only">Rate card with verification state</caption>
            <thead className="border-b border-ink15 text-xs text-ink60">
              <tr>
                <th scope="col" className="px-3 py-2 font-medium">Role</th>
                <th scope="col" className="px-3 py-2 font-medium">Rate (CAD)</th>
                <th scope="col" className="px-3 py-2 font-medium">State</th>
                <th scope="col" className="px-3 py-2 font-medium">Source and who verified</th>
                <th scope="col" className="px-3 py-2 text-right font-medium">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-ink15">
              {data.all.map((r) => (
                <tr key={r.id} className="align-top">
                  <td className="px-3 py-2.5 font-medium text-ink95">{r.role}</td>
                  <td className="px-3 py-2.5 tabular-nums text-ink80">
                    {money(r.rate, true)} <span className="text-ink50">per {r.unit}</span>
                  </td>
                  <td className="px-3 py-2.5">
                    <StatePill rec={r} usable={data.usable.has(r.id)} />
                  </td>
                  <td className="max-w-56 px-3 py-2.5 text-xs text-ink70">
                    <div className="whitespace-pre-wrap">{r.source ?? "no source"}</div>
                    <div className="mt-0.5 text-ink50">
                      {r.verified ? `verified by ${r.verified_by ?? "unknown"} on ${fmtDateTime(r.verified_at)}` : `entered by ${r.created_by}`}
                    </div>
                  </td>
                  <td className="px-3 py-2.5">
                    <RowActions
                      subject="rate"
                      rec={r}
                      usable={data.usable.has(r.id)}
                      describe={`the ${r.role} rate`}
                      onChanged={q.reload}
                      editor={(close) => <RateDialog existing={r} onClose={close} onSaved={q.reload} />}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {adding && <RateDialog onClose={() => setAdding(false)} onSaved={q.reload} />}
    </div>
  )
}

// ------------------------------------------------------------------------------------------- page

export function KnowledgePage() {
  const facts = useQuery(loadFacts, [])
  const rates = useQuery(loadRates, [])

  const checklist = facts.data && rates.data ? buildChecklist(facts.data, rates.data) : null
  const checklistError = facts.error ?? rates.error

  return (
    <div className="mx-auto max-w-6xl space-y-5">
      <PageHeader
        title="Company facts"
        subtitle="What drafts may say about the company. Only you can fill this in, and a draft may assert only a verified, sourced, unexpired fact."
      />

      {checklist ? (
        <Checklist items={checklist} />
      ) : checklistError ? (
        <ErrorNote error={checklistError} onRetry={() => void Promise.all([facts.reload(), rates.reload()])} />
      ) : (
        <Loading label="Checking what is in place" />
      )}

      <Tabs defaultValue="facts">
        <TabsList>
          <TabsTrigger value="facts">Facts{facts.data ? ` (${facts.data.all.length})` : ""}</TabsTrigger>
          <TabsTrigger value="rates">Rates{rates.data ? ` (${rates.data.all.length})` : ""}</TabsTrigger>
        </TabsList>
        <TabsContent value="facts" className="mt-3">
          <FactsSection q={facts} />
        </TabsContent>
        <TabsContent value="rates" className="mt-3">
          <RatesSection q={rates} />
        </TabsContent>
      </Tabs>
    </div>
  )
}
