"use client"

import { useState, type FormEvent } from "react"
import { EmptyState, ErrorNote, Note, PageHeader, Panel, Pill } from "@/components/kit"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { fmtDate, fmtDateTime } from "@/lib/format"
import { platformApi, type NewTenant, type Tenant } from "@/lib/platform-api"
import { usePlatformAction, usePlatformQuery } from "./hooks"
import { platformHref } from "./route"
import { Await, PlatformConfirm, TableWrap, Td, Th } from "./ui"

const SLUG = /^[a-z0-9-]{2,63}$/
const REASON_MIN = 3
const REASON_MAX = 500

/** What is wrong with the create form, in words, or null. The server still has the final say (it may refuse more). */
export function validateNewTenant(f: { slug: string; name: string; ownerEmail: string; ownerPassword: string }): string | null {
  if (!SLUG.test(f.slug.trim())) return "The short name must be 2 to 63 characters: lowercase letters, digits and hyphens only."
  if (!f.name.trim()) return "Give the business a name."
  const hasEmail = f.ownerEmail.trim() !== ""
  const hasPassword = f.ownerPassword !== ""
  if (hasEmail !== hasPassword) return "Give both the owner's email and the owner's password, or neither."
  return null
}

function CreateTenant({ onCreated }: { onCreated: (t: Tenant) => void }) {
  const [slug, setSlug] = useState("")
  const [name, setName] = useState("")
  const [ownerEmail, setOwnerEmail] = useState("")
  const [ownerPassword, setOwnerPassword] = useState("")
  const [problem, setProblem] = useState<string | null>(null)
  const [created, setCreated] = useState<Tenant | null>(null)
  const create = usePlatformAction((body: NewTenant) => platformApi.createTenant(body))

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setCreated(null)
    const bad = validateNewTenant({ slug, name, ownerEmail, ownerPassword })
    setProblem(bad)
    if (bad) return
    const body: NewTenant = { slug: slug.trim(), name: name.trim() }
    if (ownerEmail.trim() !== "") {
      body.owner_email = ownerEmail.trim()
      body.owner_password = ownerPassword
    }
    const answer = await create.run(body)
    if (answer) {
      setCreated(answer.tenant)
      setSlug("")
      setName("")
      setOwnerEmail("")
      setOwnerPassword("")
      onCreated(answer.tenant)
    }
  }

  return (
    <Panel title="Create a business">
      <form onSubmit={submit} className="grid gap-3 md:grid-cols-2" aria-label="Create a business" noValidate>
        <div className="grid gap-1.5">
          <Label htmlFor="tenant-name">Business name</Label>
          <Input id="tenant-name" value={name} onChange={(e) => setName(e.target.value)} autoComplete="off" />
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor="tenant-slug">Short name (slug)</Label>
          <Input id="tenant-slug" value={slug} onChange={(e) => setSlug(e.target.value)} autoComplete="off" placeholder="acme-ltd" aria-describedby="slug-help" />
          <p id="slug-help" className="text-[11px] text-ink50">2 to 63 characters: lowercase letters, digits, hyphens.</p>
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor="owner-email">Owner email (optional)</Label>
          <Input id="owner-email" type="email" value={ownerEmail} onChange={(e) => setOwnerEmail(e.target.value)} autoComplete="off" />
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor="owner-password">Owner starting password (optional)</Label>
          <Input id="owner-password" type="password" value={ownerPassword} onChange={(e) => setOwnerPassword(e.target.value)} autoComplete="new-password" />
        </div>
        <p className="text-[12px] text-ink60 md:col-span-2">
          Give the owner&apos;s email and password together, or leave both empty. The password is sent once, to create the account, and is not shown again.
        </p>
        <Note tone="muted" className="md:col-span-2">
          A new business starts safe: dry-run is ON, every budget is 0, it has no channels connected and its knowledge base is empty. Nothing can be sent or spent for it until its own people change that.
        </Note>
        {problem && <ErrorNote className="md:col-span-2" error={problem} />}
        {create.error && <ErrorNote className="md:col-span-2" error={create.error} />}
        {created && (
          <Note tone="ok" className="md:col-span-2">
            <span role="status">Created business “{created.name}” ({created.slug}).</span>
          </Note>
        )}
        <div className="md:col-span-2">
          <Button type="submit" disabled={create.busy}>
            {create.busy ? "Creating…" : "Create business"}
          </Button>
        </div>
      </form>
    </Panel>
  )
}

function SuspendDialog({ tenant, onClose, onDone }: { tenant: Tenant | null; onClose: () => void; onDone: () => void }) {
  const [reason, setReason] = useState("")
  const suspend = usePlatformAction((id: string, why: string) => platformApi.suspendTenant(id, why))
  const trimmed = reason.trim()
  const valid = trimmed.length >= REASON_MIN && trimmed.length <= REASON_MAX
  return (
    <PlatformConfirm
      open={tenant !== null}
      onOpenChange={(o) => {
        if (!o) {
          setReason("")
          suspend.clear()
          onClose()
        }
      }}
      title={tenant ? `Suspend ${tenant.name}?` : "Suspend"}
      description={
        <>
          <p>
            Suspending a business stops all of its jobs and sends and locks its users out. Nothing for it runs, and nobody there can sign in, until you resume it.
          </p>
          <p>A reason is required. It is recorded with the suspension.</p>
        </>
      }
      confirmLabel="Suspend business"
      busyLabel="Suspending…"
      busy={suspend.busy}
      error={suspend.error}
      confirmDisabled={!valid}
      danger
      onConfirm={async () => {
        if (!tenant) return
        const ok = await suspend.run(tenant.id, trimmed)
        if (ok) {
          setReason("")
          onDone()
        }
      }}
    >
      <div className="grid gap-1.5">
        <Label htmlFor="suspend-reason">Reason ({REASON_MIN} to {REASON_MAX} characters)</Label>
        <Textarea id="suspend-reason" value={reason} onChange={(e) => setReason(e.target.value)} maxLength={REASON_MAX} rows={3} />
      </div>
    </PlatformConfirm>
  )
}

function ResumeDialog({ tenant, onClose, onDone }: { tenant: Tenant | null; onClose: () => void; onDone: () => void }) {
  const resume = usePlatformAction((id: string) => platformApi.resumeTenant(id))
  return (
    <PlatformConfirm
      open={tenant !== null}
      onOpenChange={(o) => {
        if (!o) {
          resume.clear()
          onClose()
        }
      }}
      title={tenant ? `Resume ${tenant.name}?` : "Resume"}
      description={
        <p>
          Resuming lets this business&apos;s users sign in again and lets its jobs run again. Its own dry-run, kill switch and budgets still apply, and so do the platform controls.
        </p>
      }
      confirmLabel="Resume business"
      busyLabel="Resuming…"
      busy={resume.busy}
      error={resume.error}
      onConfirm={async () => {
        if (!tenant) return
        const ok = await resume.run(tenant.id)
        if (ok) onDone()
      }}
    />
  )
}

function CloseDialog({ tenant, onClose, onDone }: { tenant: Tenant | null; onClose: () => void; onDone: () => void }) {
  const [reason, setReason] = useState("")
  const [by, setBy] = useState("")
  const close = usePlatformAction((id: string, why: string, who: string) => platformApi.terminateTenant(id, why, who))
  const trimmed = reason.trim()
  const valid = trimmed.length >= REASON_MIN && trimmed.length <= REASON_MAX && by.trim().length >= 2
  return (
    <PlatformConfirm
      open={tenant !== null}
      onOpenChange={(o) => {
        if (!o) {
          setReason("")
          setBy("")
          close.clear()
          onClose()
        }
      }}
      title={tenant ? `Close ${tenant.name}?` : "Close"}
      description={
        <>
          <p>
            Closing a business ends its access now: nobody there can sign in, nothing runs and nothing is sent, and every support grant it gave ends.
            Its data is kept, unreadable, for the retention period, and then <strong>deleted for good</strong>: its rows, its files and its embeddings. Until
            that day you can reinstate it.
          </p>
          <p>The business must have taken its export first (Settings, Export, by its owner). Say who confirmed that.</p>
        </>
      }
      confirmLabel="Close business"
      busyLabel="Closing…"
      busy={close.busy}
      error={close.error}
      confirmDisabled={!valid}
      danger
      onConfirm={async () => {
        if (!tenant) return
        const ok = await close.run(tenant.id, trimmed, by.trim())
        if (ok) {
          setReason("")
          setBy("")
          onDone()
        }
      }}
    >
      <div className="grid gap-3">
        <div className="grid gap-1.5">
          <Label htmlFor="close-reason">Reason ({REASON_MIN} to {REASON_MAX} characters)</Label>
          <Textarea id="close-reason" value={reason} onChange={(e) => setReason(e.target.value)} maxLength={REASON_MAX} rows={3} />
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor="close-export-by">Export confirmed by</Label>
          <Input id="close-export-by" value={by} onChange={(e) => setBy(e.target.value)} autoComplete="off" />
        </div>
      </div>
    </PlatformConfirm>
  )
}

function ReinstateDialog({ tenant, onClose, onDone }: { tenant: Tenant | null; onClose: () => void; onDone: () => void }) {
  const [reason, setReason] = useState("")
  const back = usePlatformAction((id: string, why: string) => platformApi.reinstateTenant(id, why))
  const trimmed = reason.trim()
  return (
    <PlatformConfirm
      open={tenant !== null}
      onOpenChange={(o) => {
        if (!o) {
          setReason("")
          back.clear()
          onClose()
        }
      }}
      title={tenant ? `Reinstate ${tenant.name}?` : "Reinstate"}
      description={<p>The business becomes active again with everything it had. This is possible only until its deletion date.</p>}
      confirmLabel="Reinstate business"
      busyLabel="Reinstating…"
      busy={back.busy}
      error={back.error}
      confirmDisabled={trimmed.length < REASON_MIN}
      onConfirm={async () => {
        if (!tenant) return
        const ok = await back.run(tenant.id, trimmed)
        if (ok) {
          setReason("")
          onDone()
        }
      }}
    >
      <div className="grid gap-1.5">
        <Label htmlFor="reinstate-reason">Reason</Label>
        <Textarea id="reinstate-reason" value={reason} onChange={(e) => setReason(e.target.value)} maxLength={REASON_MAX} rows={3} />
      </div>
    </PlatformConfirm>
  )
}

export function TenantsPanel() {
  const q = usePlatformQuery(() => platformApi.listTenants(), [])
  const [suspending, setSuspending] = useState<Tenant | null>(null)
  const [resuming, setResuming] = useState<Tenant | null>(null)
  const [closing, setClosing] = useState<Tenant | null>(null)
  const [reinstating, setReinstating] = useState<Tenant | null>(null)

  return (
    <div className="space-y-4">
      <PageHeader title="Businesses" subtitle="Each business is a separate tenant with its own people, data and budgets." />
      <Await query={q} label="Loading businesses">
        {({ tenants }) =>
          tenants.length === 0 ? (
            <Panel>
              <EmptyState title="No businesses yet">Create the first one below.</EmptyState>
            </Panel>
          ) : (
            <TableWrap caption="Businesses">
              <thead className="border-b border-ink15 bg-ink05">
                <tr>
                  <Th>Business</Th>
                  <Th>State</Th>
                  <Th>Created</Th>
                  <Th>Actions</Th>
                </tr>
              </thead>
              <tbody className="divide-y divide-ink15">
                {tenants.map((t) => (
                  <tr key={t.id}>
                    <Td>
                      <div className="font-medium">{t.name}</div>
                      <div className="font-mono text-[11px] text-ink60">{t.slug}</div>
                    </Td>
                    <Td>
                      {t.status === "suspended" ? (
                        <>
                          <Pill tone="warn">Suspended</Pill>
                          <div className="mt-1 max-w-xs text-xs text-ink70">
                            {t.suspended_reason ? `Reason: ${t.suspended_reason}` : "No reason recorded."}
                            {t.suspended_at && <span className="block text-ink60">since {fmtDateTime(t.suspended_at)}</span>}
                          </div>
                        </>
                      ) : t.status === "terminated" ? (
                        <>
                          <Pill tone="warn">Closed</Pill>
                          <div className="mt-1 max-w-xs text-xs text-ink70">
                            {t.terminated_reason ? `Reason: ${t.terminated_reason}` : "No reason recorded."}
                            {t.deletion_due_at && <span className="block text-ink60">deleted for good on {fmtDate(t.deletion_due_at)}</span>}
                          </div>
                        </>
                      ) : t.status === "deleted" ? (
                        <>
                          <Pill tone="muted">Deleted</Pill>
                          {t.deleted_at && <div className="mt-1 text-xs text-ink60">on {fmtDate(t.deleted_at)}</div>}
                        </>
                      ) : (
                        <Pill tone="ok">Active</Pill>
                      )}
                    </Td>
                    <Td>{fmtDate(t.created_at)}</Td>
                    <Td>
                      <div className="flex flex-wrap items-center gap-2">
                        {t.status === "suspended" ? (
                          <Button size="sm" variant="outline" onClick={() => setResuming(t)} aria-label={`Resume ${t.name}`}>
                            Resume
                          </Button>
                        ) : t.status === "active" ? (
                          <Button size="sm" variant="outline" onClick={() => setSuspending(t)} aria-label={`Suspend ${t.name}`}>
                            Suspend
                          </Button>
                        ) : null}
                        {(t.status === "active" || t.status === "suspended") && (
                          <Button size="sm" variant="outline" onClick={() => setClosing(t)} aria-label={`Close ${t.name}`}>
                            Close
                          </Button>
                        )}
                        {t.status === "terminated" && (
                          <Button size="sm" variant="outline" onClick={() => setReinstating(t)} aria-label={`Reinstate ${t.name}`}>
                            Reinstate
                          </Button>
                        )}
                        {t.status === "active" && (
                          <a className="text-xs text-accent underline-offset-2 hover:underline" href={platformHref("support", t.id)} aria-label={`Support access for ${t.name}`}>
                            Support
                          </a>
                        )}
                      </div>
                    </Td>
                  </tr>
                ))}
              </tbody>
            </TableWrap>
          )
        }
      </Await>
      <CreateTenant onCreated={() => void q.reload()} />
      <SuspendDialog
        tenant={suspending}
        onClose={() => setSuspending(null)}
        onDone={() => {
          setSuspending(null)
          void q.reload()
        }}
      />
      <CloseDialog
        tenant={closing}
        onClose={() => setClosing(null)}
        onDone={() => {
          setClosing(null)
          void q.reload()
        }}
      />
      <ReinstateDialog
        tenant={reinstating}
        onClose={() => setReinstating(null)}
        onDone={() => {
          setReinstating(null)
          void q.reload()
        }}
      />
      <ResumeDialog
        tenant={resuming}
        onClose={() => setResuming(null)}
        onDone={() => {
          setResuming(null)
          void q.reload()
        }}
      />
    </div>
  )
}
