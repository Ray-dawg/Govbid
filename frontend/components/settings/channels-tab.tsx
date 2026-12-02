"use client"

import { useState, type ReactNode } from "react"
import { toast } from "sonner"
import { ErrorNote, Loading, Note, Panel, Pill } from "@/components/kit"
import { Field, SELECT_CLASS } from "@/components/settings/bits"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { api } from "@/lib/api"
import { fmtDateTime } from "@/lib/format"
import type { ChannelKind, ChannelState, ChannelsResponse } from "@/lib/tenant-types"
import { useAction, useQuery } from "@/lib/use-api"

// Mailboxes and alerts. The mailbox password is WRITE-ONLY: the server never returns it, so this screen only
// ever learns whether one is stored (`secret_set`) and never puts a value into the password field.

const str = (v: unknown): string => (typeof v === "string" ? v : v == null ? "" : String(v))

function StatusPill({ c }: { c: ChannelState }) {
  if (!c.configured) return <Pill>Not set up</Pill>
  return <Pill tone={c.enabled ? "ok" : "muted"}>{c.enabled ? "Enabled" : "Saved, not enabled"}</Pill>
}

function Footer({ c }: { c: ChannelState }) {
  if (!c.configured) return null
  return (
    <p className="mt-3 text-xs text-ink50">
      Last saved {c.updated_at ? fmtDateTime(c.updated_at) : "at an unknown time"}
      {c.updated_by ? ` by ${c.updated_by}` : ""}.
    </p>
  )
}

function useSaveChannel(kind: ChannelKind, onSaved: () => Promise<void>, done: string) {
  return useAction(async (body: { config: Record<string, unknown>; enabled: boolean; password?: string }) => {
    await api.put<{ channel: ChannelState }>(`/tenant/channels/${kind}`, body)
    toast.success(done)
    await onSaved()
    return true
  })
}

function EnabledBox({ id, checked, onChange, label }: { id: string; checked: boolean; onChange: (v: boolean) => void; label: string }) {
  return (
    <div className="flex items-center gap-2 sm:col-span-2">
      <Checkbox id={id} checked={checked} onCheckedChange={(v) => onChange(v === true)} />
      <Label htmlFor={id} className="text-[13px] font-normal text-ink90">
        {label}
      </Label>
    </div>
  )
}

// ------------------------------------------------------------------------------------- bid mailbox

function BidEmail({ c, onSaved }: { c: ChannelState; onSaved: () => Promise<void> }) {
  const cfg = c.config
  const [host, setHost] = useState(str(cfg.host))
  const [port, setPort] = useState(str(cfg.port ?? 587))
  const [security, setSecurity] = useState(str(cfg.security) || "starttls")
  const [username, setUsername] = useState(str(cfg.username))
  const [from, setFrom] = useState(str(cfg.from_address))
  const [copyTo, setCopyTo] = useState(str(cfg.copy_to))
  const [domain, setDomain] = useState(str(cfg.sending_domain))
  const [legal, setLegal] = useState(str(cfg.legal_name))
  const [enabled, setEnabled] = useState(c.enabled)
  const [password, setPassword] = useState("")
  const save = useSaveChannel("bid_email", onSaved, "Bid mailbox saved.")

  const portNum = Number(port)
  const portOk = /^\d+$/.test(port.trim()) && portNum >= 1 && portNum <= 65535
  const canSave = !!host.trim() && !!from.trim() && !!legal.trim() && portOk

  const submit = async () => {
    const ok = await save.run({
      config: {
        host: host.trim(),
        port: portNum,
        security,
        username: username.trim(),
        from_address: from.trim(),
        copy_to: copyTo.trim(),
        sending_domain: domain.trim(),
        legal_name: legal.trim(),
      },
      enabled,
      // Only sent when the person typed a new one; leaving it out keeps the stored password.
      ...(password ? { password } : {}),
    })
    if (ok) setPassword("")
  }

  return (
    <Panel title="Bid mailbox" aside={<StatusPill c={c} />}>
      <p className="mb-3 text-[13px] text-ink70">
        The mailbox bids are sent from, when a person approves one and dry-run is off. The{" "}
        <span className="font-medium text-ink90">legal name</span> is the legal entity this mailbox belongs to: a bid is only ever sent from the
        mailbox of the business whose legal name is on the package, never from another business&apos;s.
      </p>
      <form
        className="grid gap-4 sm:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault()
          if (canSave && !save.busy) void submit()
        }}
      >
        <Field id="be-legal" label="Legal name of the business" className="sm:col-span-2" hint="Exactly as it appears on your bids and registration.">
          <Input id="be-legal" value={legal} onChange={(e) => setLegal(e.target.value)} required aria-describedby="be-legal-hint" />
        </Field>
        <Field id="be-host" label="Mail server">
          <Input id="be-host" value={host} onChange={(e) => setHost(e.target.value)} required autoComplete="off" />
        </Field>
        <Field id="be-port" label="Port" hint={portOk || !port ? undefined : "A whole number from 1 to 65535."}>
          <Input id="be-port" inputMode="numeric" value={port} onChange={(e) => setPort(e.target.value)} aria-invalid={!portOk} aria-describedby="be-port-hint" />
        </Field>
        <Field id="be-security" label="Connection security" hint="Anything but an encrypted connection is refused for a server outside this machine.">
          <select id="be-security" className={SELECT_CLASS} value={security} onChange={(e) => setSecurity(e.target.value)} aria-describedby="be-security-hint">
            <option value="starttls">starttls</option>
            <option value="ssl">ssl</option>
            <option value="none">none</option>
          </select>
        </Field>
        <Field id="be-user" label="Username">
          <Input id="be-user" value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="off" />
        </Field>
        <Field id="be-from" label="Send from (address)">
          <Input id="be-from" type="email" value={from} onChange={(e) => setFrom(e.target.value)} required autoComplete="off" />
        </Field>
        <Field id="be-domain" label="Sending domain" hint="Must be the domain of the address above. Left empty, it is taken from it.">
          <Input id="be-domain" value={domain} onChange={(e) => setDomain(e.target.value)} aria-describedby="be-domain-hint" autoComplete="off" />
        </Field>
        <Field id="be-copy" label="Copy every bid to (optional)" className="sm:col-span-2">
          <Input id="be-copy" type="email" value={copyTo} onChange={(e) => setCopyTo(e.target.value)} autoComplete="off" />
        </Field>
        <Field
          id="be-password"
          label="New mailbox password"
          className="sm:col-span-2"
          hint={
            <>
              <span role="status" className="font-medium text-ink80">
                {c.secret_set ? "A password is stored." : "No password stored."}
              </span>{" "}
              It is never shown. Type a new one only to replace it; leave this empty to keep the stored one.
            </>
          }
        >
          <Input
            id="be-password"
            type="password"
            autoComplete="new-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            aria-describedby="be-password-hint"
          />
        </Field>
        <EnabledBox id="be-enabled" checked={enabled} onChange={setEnabled} label="Use this mailbox for bids" />
        {save.error && <ErrorNote error={save.error} className="sm:col-span-2" />}
        <div className="sm:col-span-2">
          <Button type="submit" disabled={!canSave || save.busy}>
            {save.busy ? "Saving…" : "Save bid mailbox"}
          </Button>
        </div>
      </form>
      <Footer c={c} />
    </Panel>
  )
}

// ------------------------------------------------------------------------------------- alerts

function Notify({ c, onSaved, whatsappOn }: { c: ChannelState; onSaved: () => Promise<void>; whatsappOn: boolean }) {
  const cfg = c.config
  const [to, setTo] = useState(str(cfg.email_to))
  const [from, setFrom] = useState(str(cfg.from_address))
  const [wa, setWa] = useState(str(cfg.whatsapp_to))
  const [enabled, setEnabled] = useState(c.enabled)
  const save = useSaveChannel("notify", onSaved, "Alert recipients saved.")
  return (
    <Panel title="Alert recipients" aside={<StatusPill c={c} />}>
      <p className="mb-3 text-[13px] text-ink70">Where this business&apos;s alerts are delivered, when dry-run is off. Alerts are always kept in the Inbox.</p>
      <form
        className="grid gap-4 sm:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault()
          if (!save.busy) void save.run({ config: { email_to: to.trim(), from_address: from.trim(), whatsapp_to: wa.trim() }, enabled })
        }}
      >
        <Field id="n-to" label="Send alerts to (email)">
          <Input id="n-to" type="email" value={to} onChange={(e) => setTo(e.target.value)} autoComplete="off" />
        </Field>
        <Field id="n-from" label="Send alerts from (email)">
          <Input id="n-from" type="email" value={from} onChange={(e) => setFrom(e.target.value)} autoComplete="off" />
        </Field>
        {whatsappOn && (
          <Field id="n-wa" label="WhatsApp number for alerts" className="sm:col-span-2" hint="Digits only, with the country code, no plus sign.">
            <Input id="n-wa" inputMode="numeric" value={wa} onChange={(e) => setWa(e.target.value)} aria-describedby="n-wa-hint" autoComplete="off" />
          </Field>
        )}
        <EnabledBox id="n-enabled" checked={enabled} onChange={setEnabled} label="Deliver alerts to these recipients" />
        {save.error && <ErrorNote error={save.error} className="sm:col-span-2" />}
        <div className="sm:col-span-2">
          <Button type="submit" disabled={save.busy}>
            {save.busy ? "Saving…" : "Save alert recipients"}
          </Button>
        </div>
      </form>
      <Footer c={c} />
    </Panel>
  )
}

// ------------------------------------------------------------------------------------- WhatsApp

function WhatsApp({ c, onSaved }: { c: ChannelState; onSaved: () => Promise<void> }) {
  const numbers = Array.isArray(c.config.numbers) ? (c.config.numbers as unknown[]).map(str) : []
  const [text, setText] = useState(numbers.join("\n"))
  const [enabled, setEnabled] = useState(c.enabled)
  const save = useSaveChannel("whatsapp", onSaved, "WhatsApp numbers saved.")
  const parsed = text.split(/[\s,;]+/).filter(Boolean)
  return (
    <Panel title="WhatsApp numbers allowed to message the system" aside={<StatusPill c={c} />}>
      <p className="mb-3 text-[13px] text-ink70">
        Only a message from one of these numbers is answered. Digits only, with the country code and no plus sign, one per line.
      </p>
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault()
          if (!save.busy) void save.run({ config: { numbers: parsed }, enabled })
        }}
      >
        <Field id="wa-numbers" label="Numbers">
          <Textarea id="wa-numbers" rows={3} value={text} onChange={(e) => setText(e.target.value)} inputMode="numeric" />
        </Field>
        <EnabledBox id="wa-enabled" checked={enabled} onChange={setEnabled} label="Accept WhatsApp messages from these numbers" />
        {save.error && <ErrorNote error={save.error} />}
        <div>
          <Button type="submit" disabled={save.busy}>
            {save.busy ? "Saving…" : "Save WhatsApp numbers"}
          </Button>
        </div>
      </form>
      <Footer c={c} />
    </Panel>
  )
}

const EMPTY: ChannelState = { configured: false, enabled: false, config: {}, secret_set: false, updated_at: null, updated_by: null }

export function ChannelsTab(): ReactNode {
  const q = useQuery(() => api.get<ChannelsResponse>("/tenant/channels"), [])
  if (q.loading) return <Loading label="Loading mailboxes and alerts" />
  if (q.error && !q.data) return <ErrorNote error={q.error} onRetry={() => void q.reload()} />
  if (!q.data) return null
  const ch = q.data.channels
  const reload = async () => {
    await q.reload()
  }
  // The forms start from what is saved; a `key` that changes with the save time re-reads them after a save.
  const key = (k: ChannelKind) => `${k}:${ch[k]?.updated_at ?? "none"}:${ch[k]?.secret_set ? "s" : "n"}`
  return (
    <div className="space-y-5">
      {q.error && <ErrorNote error={`Could not refresh (${q.error.message}). What is shown may be out of date.`} onRetry={() => void q.reload()} />}
      <Note tone="muted">
        These belong to this business only. Another business&apos;s bids never use this mailbox, and these never use theirs. Passwords are never shown
        or sent back to this page.
      </Note>
      <BidEmail key={key("bid_email")} c={{ ...EMPTY, ...ch.bid_email }} onSaved={reload} />
      <Notify key={key("notify")} c={{ ...EMPTY, ...ch.notify }} onSaved={reload} whatsappOn={ch.whatsapp?.platform_available !== false} />
      {ch.whatsapp?.platform_available === false ? (
        <Note tone="muted">WhatsApp is not available on this platform: alerts reach you by email and in the Inbox.</Note>
      ) : (
        <WhatsApp key={key("whatsapp")} c={{ ...EMPTY, ...ch.whatsapp }} onSaved={reload} />
      )}
    </div>
  )
}
