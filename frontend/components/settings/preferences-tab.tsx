"use client"

import { useState } from "react"
import { toast } from "sonner"
import { ErrorNote, Loading, Panel } from "@/components/kit"
import { Field, SELECT_CLASS, splitList } from "@/components/settings/bits"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { api } from "@/lib/api"
import type { TenantSettings } from "@/lib/tenant-types"
import { useAction, useQuery } from "@/lib/use-api"

// Preferences: which shared tenders become this business's bids, and how much time and alerting it wants.
// A business may ask for MORE time to close than the platform floor, never less; alerts may only be stricter
// and fewer. The server checks all of it and explains a refusal, which is shown as written.

const same = (a: string[], b: string[]) => a.length === b.length && a.every((x, i) => x === b[i])
const lines = (xs: string[]) => xs.join("\n")

function Form({ s, onSaved }: { s: TenantSettings; onSaved: () => Promise<void> }) {
  const [departments, setDepartments] = useState(lines(s.interest.departments))
  const [categories, setCategories] = useState(lines(s.interest.categories))
  const [keywords, setKeywords] = useState(lines(s.interest.keywords))
  const [hours, setHours] = useState(s.min_hours_to_close == null ? "" : String(s.min_hours_to_close))
  const [severity, setSeverity] = useState(s.notify_min_severity ?? "")
  const [perDay, setPerDay] = useState(s.notify_max_per_day == null ? "" : String(s.notify_max_per_day))

  const wholeOrBlank = (v: string) => v.trim() === "" || /^\d+$/.test(v.trim())
  const hoursProblem = wholeOrBlank(hours) ? null : "Enter a whole number of hours, or leave it empty to use the platform's."
  const perDayProblem = wholeOrBlank(perDay) ? null : "Enter a whole number, or leave it empty to use the platform's."

  const changes: Record<string, unknown> = {}
  const nd = splitList(departments)
  const nc = splitList(categories)
  const nk = splitList(keywords)
  if (!same(nd, s.interest.departments) || !same(nc, s.interest.categories) || !same(nk, s.interest.keywords)) {
    changes.interest = { departments: nd, categories: nc, keywords: nk }
  }
  const hoursValue = hours.trim() === "" ? null : Number(hours)
  if (!hoursProblem && hoursValue !== s.min_hours_to_close) changes.min_hours_to_close = hoursValue
  if ((severity || null) !== s.notify_min_severity) changes.notify_min_severity = severity || null
  const perDayValue = perDay.trim() === "" ? null : Number(perDay)
  if (!perDayProblem && perDayValue !== s.notify_max_per_day) changes.notify_max_per_day = perDayValue
  const dirty = Object.keys(changes).length > 0

  const save = useAction(async () => {
    await api.put<TenantSettings>("/tenant/settings", changes)
    toast.success("Preferences saved.")
    await onSaved()
    return true
  })

  return (
    <form
      className="space-y-5"
      onSubmit={(e) => {
        e.preventDefault()
        if (dirty && !hoursProblem && !perDayProblem && !save.busy) void save.run()
      }}
    >
      <Panel title="Which tenders become your bids">
        <p className="mb-3 text-[13px] text-ink70">
          Tenders are shared across the platform. These filters decide which ones become this business&apos;s bids.{" "}
          <span className="font-medium text-ink90">Empty means everything in scope.</span> One entry per line (or separated by commas).
        </p>
        <div className="grid gap-4 sm:grid-cols-3">
          <Field id="p-dep" label="Departments">
            <Textarea id="p-dep" rows={4} value={departments} onChange={(e) => setDepartments(e.target.value)} />
          </Field>
          <Field id="p-cat" label="Categories">
            <Textarea id="p-cat" rows={4} value={categories} onChange={(e) => setCategories(e.target.value)} />
          </Field>
          <Field id="p-kw" label="Keywords" hint="A tender must mention at least one.">
            <Textarea id="p-kw" rows={4} value={keywords} onChange={(e) => setKeywords(e.target.value)} aria-describedby="p-kw-hint" />
          </Field>
        </div>
      </Panel>

      <Panel title="Time and alerts">
        <div className="grid gap-4 sm:grid-cols-3">
          <Field
            id="p-hours"
            label="Least time to close (hours)"
            hint={
              hoursProblem ?? `In force now: ${s.effective.min_hours_to_close} hours. You can ask for more than the platform's minimum, never less.`
            }
          >
            <Input id="p-hours" inputMode="numeric" value={hours} onChange={(e) => setHours(e.target.value)} aria-invalid={!!hoursProblem} aria-describedby="p-hours-hint" />
          </Field>
          <Field id="p-sev" label="Lowest severity to alert outside the app" hint="Can only be stricter than the platform's floor.">
            <select id="p-sev" className={SELECT_CLASS} value={severity} onChange={(e) => setSeverity(e.target.value)} aria-describedby="p-sev-hint">
              <option value="">Platform default</option>
              <option value="info">info</option>
              <option value="attention">attention</option>
              <option value="urgent">urgent</option>
            </select>
          </Field>
          <Field id="p-cap" label="Most alerts per day" hint={perDayProblem ?? "Can only be lower than the platform's cap. Empty uses the platform's."}>
            <Input id="p-cap" inputMode="numeric" value={perDay} onChange={(e) => setPerDay(e.target.value)} aria-invalid={!!perDayProblem} aria-describedby="p-cap-hint" />
          </Field>
        </div>
      </Panel>

      {save.error && <ErrorNote error={save.error} />}
      <div className="flex items-center gap-3">
        <Button type="submit" disabled={!dirty || !!hoursProblem || !!perDayProblem || save.busy}>
          {save.busy ? "Saving…" : "Save preferences"}
        </Button>
        {!dirty && <span className="text-xs text-ink50">No unsaved changes</span>}
      </div>
    </form>
  )
}

export function PreferencesTab() {
  const q = useQuery(() => api.get<TenantSettings>("/tenant/settings"), [])
  if (q.loading) return <Loading label="Loading preferences" />
  if (q.error && !q.data) return <ErrorNote error={q.error} onRetry={() => void q.reload()} />
  if (!q.data) return null
  // Re-mount after a save so the form shows what the server now holds.
  const key = JSON.stringify([q.data.interest, q.data.min_hours_to_close, q.data.notify_min_severity, q.data.notify_max_per_day])
  return <Form key={key} s={q.data} onSaved={q.reload} />
}
