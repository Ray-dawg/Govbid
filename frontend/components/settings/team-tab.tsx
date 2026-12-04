"use client"

import { useState } from "react"
import { toast } from "sonner"
import { ConfirmDialog } from "@/components/confirm-dialog"
import { ErrorNote, Loading, Note, Panel, Pill } from "@/components/kit"
import { Field, SELECT_CLASS } from "@/components/settings/bits"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { api } from "@/lib/api"
import { fmtDateTime } from "@/lib/format"
import { OWNER_REASON, useRole, useSession } from "@/lib/session"
import type { TeamUser } from "@/lib/tenant-types"
import type { Role } from "@/lib/types"
import { useAction, useQuery } from "@/lib/use-api"

const ROLES: Role[] = ["viewer", "approver", "owner"]
const ROLE_HELP: Record<Role, string> = {
  viewer: "can read everything and change nothing",
  approver: "can work bids, approve and reject the earlier steps, edit drafts, upload documents, confirm or cancel submissions. Cannot release a bid unless the owner gives that permission",
  owner: "can do everything, including controls, company facts, team, mailboxes, settings, support access and export",
}

function UserRow({ u, isOwner, isMe, onChanged }: { u: TeamUser; isOwner: boolean; isMe: boolean; onChanged: () => Promise<void> }) {
  const [resetting, setResetting] = useState(false)
  const [reason, setReason] = useState("")
  const reset = useAction(async () => {
    await api.post<{ reset: boolean }>(`/tenant/users/${encodeURIComponent(u.id)}/mfa/reset`, { reason: reason.trim() })
    await onChanged()
    setResetting(false)
    setReason("")
    toast.success(`Second factor of ${u.email} reset. They set up a new one at their next sign-in.`)
    return true
  })
  const change = useAction(async (changes: { role?: Role; is_active?: boolean; can_release?: boolean }) => {
    await api.patch<{ user: TeamUser }>(`/tenant/users/${encodeURIComponent(u.id)}`, changes)
    await onChanged()
    return true
  })
  return (
    <>
      <tr className="align-top">
        <td className="px-3 py-2.5 text-ink95">
          {u.email}
          {isMe && <span className="ml-2 text-xs text-ink50">(you)</span>}
        </td>
        <td className="px-3 py-2.5">
          {isOwner ? (
            <select
              aria-label={`Role of ${u.email}`}
              className={SELECT_CLASS}
              value={u.role}
              disabled={change.busy}
              onChange={(e) => void change.run({ role: e.target.value as Role })}
            >
              {ROLES.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </select>
          ) : (
            <Pill>{u.role}</Pill>
          )}
        </td>
        <td className="px-3 py-2.5">
          {u.role === "owner" ? (
            <Pill tone="ok">Always</Pill>
          ) : u.role === "approver" && isOwner ? (
            <label className="flex items-center gap-2 text-xs text-ink80">
              <input
                type="checkbox"
                aria-label={`${u.email} may release bids`}
                checked={u.can_release}
                disabled={change.busy}
                onChange={(e) => void change.run({ can_release: e.target.checked })}
              />
              {u.can_release ? "May release" : "Cannot release"}
            </label>
          ) : u.role === "approver" ? (
            <Pill tone={u.can_release ? "ok" : "muted"}>{u.can_release ? "May release" : "Cannot release"}</Pill>
          ) : (
            <span className="text-xs text-ink50">Not applicable</span>
          )}
        </td>
        <td className="px-3 py-2.5">
          {u.mfa_enrolled ? (
            <Pill tone="ok">Set up</Pill>
          ) : u.mfa_required ? (
            <Pill tone="warn" title="Must set one up at their next sign-in">
              Required, not set up
            </Pill>
          ) : (
            <span className="text-xs text-ink50">Optional</span>
          )}
        </td>
        <td className="px-3 py-2.5">
          <Pill tone={u.is_active ? "ok" : "muted"}>{u.is_active ? "Active" : "Deactivated"}</Pill>
        </td>
        <td className="whitespace-nowrap px-3 py-2.5 text-xs text-ink70">{u.last_login_at ? fmtDateTime(u.last_login_at) : "Never signed in"}</td>
        <td className="px-3 py-2.5 text-right">
          {isOwner && (
            <div className="flex flex-wrap justify-end gap-2">
              {!isMe && u.mfa_enrolled && (
                <Button size="sm" variant="outline" disabled={change.busy} onClick={() => setResetting(true)} aria-label={`Reset the second factor of ${u.email}`}>
                  Reset second factor
                </Button>
              )}
              <Button size="sm" variant="outline" disabled={change.busy} onClick={() => void change.run({ is_active: !u.is_active })}>
                {change.busy ? "Saving…" : u.is_active ? "Deactivate" : "Reactivate"}
              </Button>
            </div>
          )}
          <ConfirmDialog
            open={resetting}
            onOpenChange={(o) => {
              setResetting(o)
              if (!o) reset.clear()
            }}
            title={`Reset the second factor of ${u.email}?`}
            description={
              <>
                <p>
                  Use this only if they have lost their phone <strong>and</strong> their recovery codes, and you have checked it is really them. They are signed out everywhere and must set up a new
                  authenticator the next time they sign in. Their password does not change. This is written to your audit log with your reason.
                </p>
                <p>Platform support cannot do this for you, and neither can anyone with a support grant.</p>
              </>
            }
            confirmLabel="Reset second factor"
            busyLabel="Resetting…"
            busy={reset.busy}
            error={reset.error}
            onConfirm={() => void reset.run()}
            confirmDisabled={reason.trim().length < 3}
            danger
          >
            <div className="grid gap-1.5">
              <label htmlFor={`reset-reason-${u.id}`} className="text-xs font-medium text-ink80">
                Why (kept in the audit log)
              </label>
              <Input id={`reset-reason-${u.id}`} value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} />
            </div>
          </ConfirmDialog>
        </td>
      </tr>
      {change.error && (
        <tr>
          <td colSpan={7} className="px-3 pb-2">
            <ErrorNote error={change.error} />
          </td>
        </tr>
      )}
    </>
  )
}

function AddUser({ onAdded }: { onAdded: () => Promise<void> }) {
  const [email, setEmail] = useState("")
  const [password, setPassword] = useState("")
  const [role, setRole] = useState<Role>("viewer")
  const add = useAction(async () => {
    await api.post<{ user: TeamUser }>("/tenant/users", { email: email.trim(), password, role })
    return true
  })
  const submit = async () => {
    const ok = await add.run()
    if (ok) {
      // The password is write-only: it is cleared the moment it has been sent and never shown again.
      setEmail("")
      setPassword("")
      setRole("viewer")
      toast.success("User added.")
      await onAdded()
    }
  }
  return (
    <Panel title="Add a person">
      <form
        className="grid gap-4 sm:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault()
          if (!add.busy) void submit()
        }}
      >
        <Field id="u-email" label="Email">
          <Input id="u-email" type="email" autoComplete="off" required value={email} onChange={(e) => setEmail(e.target.value)} />
        </Field>
        <Field id="u-role" label="Role" hint={ROLE_HELP[role]}>
          <select id="u-role" className={SELECT_CLASS} value={role} onChange={(e) => setRole(e.target.value as Role)} aria-describedby="u-role-hint">
            {ROLES.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </select>
        </Field>
        <Field id="u-password" label="Starting password" hint="At least 12 characters, with letters. Tell the person in person; it is never shown again." className="sm:col-span-2">
          <Input
            id="u-password"
            type="password"
            autoComplete="new-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            aria-describedby="u-password-hint"
          />
        </Field>
        {add.error && <ErrorNote error={add.error} className="sm:col-span-2" />}
        <div className="sm:col-span-2">
          <Button type="submit" disabled={add.busy || !email.trim() || !password}>
            {add.busy ? "Adding…" : "Add person"}
          </Button>
        </div>
      </form>
    </Panel>
  )
}

export function TeamTab() {
  const { isOwner } = useRole()
  const { user } = useSession()
  const q = useQuery(() => api.get<{ users: TeamUser[] }>("/tenant/users"), [])
  return (
    <div className="space-y-5">
      {!isOwner && <Note tone="muted">{OWNER_REASON} You can see who is on the team but not change it.</Note>}
      <Panel title="Team" aside={q.data ? `${q.data.users.length} ${q.data.users.length === 1 ? "person" : "people"}` : undefined}>
        {q.loading && <Loading label="Loading the team" />}
        {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} />}
        {q.data && (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-[13px]">
              <caption className="sr-only">People who can sign in to this business</caption>
              <thead className="border-b border-ink15 text-xs text-ink60">
                <tr>
                  <th scope="col" className="px-3 py-2 font-medium">Email</th>
                  <th scope="col" className="px-3 py-2 font-medium">Role</th>
                  <th scope="col" className="px-3 py-2 font-medium">Can release bids</th>
                  <th scope="col" className="px-3 py-2 font-medium">Second factor</th>
                  <th scope="col" className="px-3 py-2 font-medium">State</th>
                  <th scope="col" className="px-3 py-2 font-medium">Last sign-in</th>
                  <th scope="col" className="px-3 py-2 font-medium">
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-ink15">
                {q.data.users.map((u) => (
                  <UserRow key={u.id} u={u} isOwner={isOwner} isMe={u.email === user?.email} onChanged={q.reload} />
                ))}
              </tbody>
            </table>
          </div>
        )}
        <ul className="mt-3 space-y-0.5 text-xs text-ink60">
          {ROLES.map((r) => (
            <li key={r}>
              <span className="font-medium text-ink80">{r}</span>: {ROLE_HELP[r]}
            </li>
          ))}
        </ul>
      </Panel>
      {isOwner && <AddUser onAdded={q.reload} />}
    </div>
  )
}
