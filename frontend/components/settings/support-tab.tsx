"use client"

import { useState } from "react"
import { toast } from "sonner"
import { ConfirmDialog } from "@/components/confirm-dialog"
import { ErrorNote, Loading, Note, Panel, Pill } from "@/components/kit"
import { Field } from "@/components/settings/bits"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { api } from "@/lib/api"
import { fmtDateTime } from "@/lib/format"
import { hrefFor } from "@/lib/router"
import type { SupportGrant } from "@/lib/tenant-types"
import { useAction, useQuery } from "@/lib/use-api"

function GrantForm({ onGranted }: { onGranted: () => Promise<void> }) {
  const [reason, setReason] = useState("")
  const [hours, setHours] = useState("24")
  const hoursNum = Number(hours)
  const hoursOk = /^\d+$/.test(hours.trim()) && hoursNum >= 1 && hoursNum <= 168
  const reasonOk = reason.trim().length >= 3 && reason.trim().length <= 500
  const create = useAction(async () => {
    await api.post<{ grant: SupportGrant }>("/tenant/support-grants", { reason: reason.trim(), hours: hoursNum })
    return true
  })
  return (
    <Panel title="Let the platform look, for a while">
      <form
        className="grid gap-4 sm:grid-cols-[1fr_10rem]"
        onSubmit={(e) => {
          e.preventDefault()
          if (!reasonOk || !hoursOk || create.busy) return
          void (async () => {
            if (await create.run()) {
              setReason("")
              setHours("24")
              toast.success("Support access granted.")
              await onGranted()
            }
          })()
        }}
      >
        <Field id="sg-reason" label="Reason" hint="3 to 500 characters. Recorded with the grant.">
          <Textarea id="sg-reason" rows={2} value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} aria-describedby="sg-reason-hint" />
        </Field>
        <Field id="sg-hours" label="For how many hours" hint={hoursOk ? "1 to 168 (one week)." : "A whole number from 1 to 168."}>
          <Input id="sg-hours" inputMode="numeric" value={hours} onChange={(e) => setHours(e.target.value)} aria-invalid={!hoursOk} aria-describedby="sg-hours-hint" />
        </Field>
        {create.error && <ErrorNote error={create.error} className="sm:col-span-2" />}
        <div className="sm:col-span-2">
          <Button type="submit" disabled={!reasonOk || !hoursOk || create.busy}>
            {create.busy ? "Granting…" : "Grant support access"}
          </Button>
        </div>
      </form>
    </Panel>
  )
}

function GrantRow({ g, onChanged }: { g: SupportGrant; onChanged: () => Promise<void> }) {
  const [confirming, setConfirming] = useState(false)
  const revoke = useAction(async () => {
    await api.delete<{ revoked: boolean }>(`/tenant/support-grants/${encodeURIComponent(g.id)}`)
    return true
  })
  return (
    <tr className="align-top">
      <td className="max-w-xs break-words px-3 py-2.5 text-ink90">{g.reason}</td>
      <td className="px-3 py-2.5 text-xs text-ink70">{g.granted_by}</td>
      <td className="whitespace-nowrap px-3 py-2.5 text-xs text-ink70">{fmtDateTime(g.created_at)}</td>
      <td className="whitespace-nowrap px-3 py-2.5 text-xs text-ink70">{fmtDateTime(g.expires_at)}</td>
      <td className="px-3 py-2.5">
        {g.revoked_at ? <Pill>Revoked</Pill> : g.active ? <Pill tone="warn">Active</Pill> : <Pill>Expired</Pill>}
      </td>
      <td className="px-3 py-2.5 text-right">
        {g.active && !g.revoked_at && (
          <>
            <Button size="sm" variant="outline" onClick={() => { revoke.clear(); setConfirming(true) }}>
              Revoke
            </Button>
            <ConfirmDialog
              open={confirming}
              onOpenChange={setConfirming}
              title="Revoke this support access?"
              description={<p>Platform staff lose the ability to look at this business&apos;s bids straight away. You can grant access again later.</p>}
              confirmLabel="Revoke access"
              busyLabel="Revoking…"
              busy={revoke.busy}
              error={revoke.error}
              onConfirm={() =>
                void (async () => {
                  if (await revoke.run()) {
                    setConfirming(false)
                    toast.success("Support access revoked.")
                    await onChanged()
                  }
                })()
              }
            />
          </>
        )}
      </td>
    </tr>
  )
}

export function SupportTab() {
  const q = useQuery(() => api.get<{ grants: SupportGrant[] }>("/tenant/support-grants"), [])
  return (
    <div className="space-y-5">
      <Note tone="muted">
        By default nobody at the platform can see this business&apos;s bids. A grant lets platform staff look, read-only, for a limited time. Every look
        is written to your audit log as a <span className="font-medium">support</span> event.{" "}
        <a className="text-accent hover:underline" href={hrefFor("activity", [], { type: "support" })}>
          See the support entries in the audit log
        </a>
        .
      </Note>
      <GrantForm onGranted={q.reload} />
      <Panel title="Grants">
        {q.loading && <Loading label="Loading grants" />}
        {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} />}
        {q.data &&
          (q.data.grants.length === 0 ? (
            <p className="text-[13px] text-ink60">No access has ever been granted. Nobody at the platform can see this business&apos;s bids.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-[13px]">
                <caption className="sr-only">Support access grants</caption>
                <thead className="border-b border-ink15 text-xs text-ink60">
                  <tr>
                    <th scope="col" className="px-3 py-2 font-medium">Reason</th>
                    <th scope="col" className="px-3 py-2 font-medium">Granted by</th>
                    <th scope="col" className="px-3 py-2 font-medium">Granted</th>
                    <th scope="col" className="px-3 py-2 font-medium">Expires</th>
                    <th scope="col" className="px-3 py-2 font-medium">State</th>
                    <th scope="col" className="px-3 py-2 font-medium">
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-ink15">
                  {q.data.grants.map((g) => (
                    <GrantRow key={g.id} g={g} onChanged={q.reload} />
                  ))}
                </tbody>
              </table>
            </div>
          ))}
      </Panel>
    </div>
  )
}
