"use client"

import { useState, type FormEvent } from "react"
import { ErrorNote, Note } from "@/components/kit"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import type { Enrolment } from "@/lib/types"

// The second step of signing in, and setting up and replacing a second factor, shared by the business's sign-in, the
// platform staff's sign-in and the Security screens. Each door supplies how to talk to its own server; this holds no
// secret longer than it is on screen (the setup key and the recovery codes live in this component's state and go with it).

/** The two doors have different error classes; both carry a status and the server's own words. */
interface Failure {
  status?: number
  message: string
}

/** What the server said, in words a person can act on. */
export function sayWhy(e: unknown): string {
  const f = e as Failure | null
  if (f && f.status === 429) return "Too many attempts. Wait a minute and try again."
  if (f && typeof f.message === "string" && f.message) return f.message
  return "Something went wrong. Nothing was changed; try again."
}

/** Both doors' answers to the second step. `recovery_codes` is present when a factor was just set up. */
export interface ChallengeApi<S> {
  verify: (challenge: string, code: string) => Promise<S>
  begin: (challenge: string) => Promise<Enrolment>
  confirm: (challenge: string, code: string) => Promise<S & { recovery_codes: string[] }>
}

/** The key in groups of four, which is how an authenticator app shows and accepts it. */
export function groupKey(secret: string): string {
  return secret.replace(/\s+/g, "").replace(/(.{4})/g, "$1 ").trim()
}

export function RecoveryCodes({ codes, onContinue, continueLabel = "Continue" }: { codes: string[]; onContinue: () => void; continueLabel?: string }) {
  const [saved, setSaved] = useState(false)
  const [copied, setCopied] = useState<"yes" | "no" | null>(null)
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(codes.join("\n"))
      setCopied("yes")
    } catch {
      setCopied("no")
    }
  }
  return (
    <div className="space-y-3">
      <h2 className="text-sm font-semibold text-ink95">Save your recovery codes</h2>
      <p className="text-xs leading-relaxed text-ink70">
        If you lose your phone, each of these gets you in <strong>once</strong>. They are shown now and never again. Keep them somewhere other than the phone: a password manager, or on paper.
      </p>
      <ul aria-label="Recovery codes" className="grid grid-cols-2 gap-x-4 gap-y-1 rounded-md border border-ink15 bg-ink05 p-3 font-mono text-[13px] text-ink95">
        {codes.map((c) => (
          <li key={c}>{c}</li>
        ))}
      </ul>
      <div className="flex items-center gap-3">
        <Button type="button" size="sm" variant="outline" onClick={() => void copy()}>
          Copy the codes
        </Button>
        {copied === "yes" && <span className="text-xs text-ink60">Copied.</span>}
        {copied === "no" && <span className="text-xs text-ink60">Could not copy: select and copy them by hand.</span>}
      </div>
      <label className="flex items-start gap-2 text-xs text-ink80">
        <input type="checkbox" className="mt-0.5" checked={saved} onChange={(e) => setSaved(e.target.checked)} />I have saved these codes somewhere safe.
      </label>
      <Button type="button" className="w-full" disabled={!saved} onClick={onContinue}>
        {continueLabel}
      </Button>
    </div>
  )
}

/** The setup key, the link for a phone, and the box for the first code. Used at first sign-in and when replacing a device. */
export function EnrolForm({
  enrolment,
  onConfirm,
  busy,
  error,
  confirmLabel,
}: {
  enrolment: Enrolment
  onConfirm: (code: string) => void
  busy: boolean
  error: string | null
  confirmLabel: string
}) {
  const [code, setCode] = useState("")
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (!busy && code.trim()) onConfirm(code.trim())
  }
  return (
    <form onSubmit={submit} className="space-y-3">
      <ol className="list-decimal space-y-2 pl-5 text-xs leading-relaxed text-ink70">
        <li>
          In your authenticator app (1Password, Google Authenticator, Authy, Microsoft Authenticator...) add an account and choose <em>enter a setup key</em>. Make it <em>time-based</em>.
        </li>
        <li>
          Enter this key: <br />
          <code aria-label="Setup key" className="mt-1 inline-block select-all rounded border border-ink15 bg-ink05 px-2 py-1 font-mono text-[13px] tracking-wider text-ink95">
            {groupKey(enrolment.secret)}
          </code>
          <span className="mt-1 block">
            On a phone, <a className="text-accent underline" href={enrolment.uri}>open it in your authenticator app</a> instead.
          </span>
        </li>
        <li>Type the 6-digit code the app now shows.</li>
      </ol>
      <div className="grid gap-1.5">
        <Label htmlFor="enrol-code">6-digit code</Label>
        <Input id="enrol-code" inputMode="numeric" autoComplete="one-time-code" autoFocus required maxLength={12} value={code} onChange={(e) => setCode(e.target.value)} />
      </div>
      {error && <ErrorNote error={error} />}
      <Button type="submit" className="w-full" disabled={busy || !code.trim()}>
        {busy ? "Checking…" : confirmLabel}
      </Button>
    </form>
  )
}

type Phase = "code" | "intro" | "key" | "codes"

/**
 * Finish a sign-in that the password started. `kind` is what the server asked for: show a code ("verify"), or set up
 * the second factor this person must have ("enrol"). `onSignedIn` is called with the server's answer once the person is in
 * (after they have saved their recovery codes, if they were just given some).
 */
export function SecondFactorStep<S>({
  kind,
  challenge,
  api,
  onSignedIn,
  onStartOver,
}: {
  kind: "verify" | "enrol"
  challenge: string
  api: ChallengeApi<S>
  onSignedIn: (answer: S) => void
  onStartOver: () => void
}) {
  const [phase, setPhase] = useState<Phase>(kind === "verify" ? "code" : "intro")
  const [code, setCode] = useState("")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [enrolment, setEnrolment] = useState<Enrolment | null>(null)
  const [answer, setAnswer] = useState<(S & { recovery_codes: string[] }) | null>(null)

  const guarded = async <T,>(fn: () => Promise<T>): Promise<T | undefined> => {
    setBusy(true)
    setError(null)
    try {
      return await fn()
    } catch (e) {
      setError(sayWhy(e))
      return undefined
    } finally {
      setBusy(false)
    }
  }

  const verify = async (e: FormEvent) => {
    e.preventDefault()
    const got = await guarded(() => api.verify(challenge, code.trim()))
    if (got !== undefined) onSignedIn(got)
    else setCode("")
  }

  const begin = async () => {
    const got = await guarded(() => api.begin(challenge))
    if (got) {
      setEnrolment(got)
      setPhase("key")
    }
  }

  const confirm = async (typed: string) => {
    const got = await guarded(() => api.confirm(challenge, typed))
    if (got) {
      setEnrolment(null) // the setup key is not needed again and is not kept
      setAnswer(got)
      setPhase("codes")
    }
  }

  return (
    <div className="space-y-4">
      {phase === "code" && (
        <form onSubmit={verify} className="space-y-3" aria-labelledby="second-step-title">
          <div>
            <h2 id="second-step-title" className="text-sm font-semibold text-ink95">
              One more step
            </h2>
            <p className="mt-1 text-xs leading-relaxed text-ink70">Enter the 6-digit code from your authenticator app.</p>
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor="mfa-code">Code</Label>
            <Input id="mfa-code" autoComplete="one-time-code" autoFocus required maxLength={32} value={code} onChange={(e) => setCode(e.target.value)} />
            <p className="text-[11px] leading-relaxed text-ink50">Lost your phone? Type one of your recovery codes here instead. Each works once.</p>
          </div>
          {error && <ErrorNote error={error} />}
          <Button type="submit" className="w-full" disabled={busy || !code.trim()}>
            {busy ? "Checking…" : "Sign in"}
          </Button>
        </form>
      )}

      {phase === "intro" && (
        <div className="space-y-3">
          <h2 className="text-sm font-semibold text-ink95">Set up your second factor</h2>
          <Note tone="accent">
            Your role needs a second step at every sign-in: a code from an authenticator app on your phone. It takes a minute, and then you are in.
          </Note>
          {error && <ErrorNote error={error} />}
          <Button type="button" className="w-full" disabled={busy} onClick={() => void begin()}>
            {busy ? "One moment…" : "Show my setup key"}
          </Button>
        </div>
      )}

      {phase === "key" && enrolment && (
        <div className="space-y-3">
          <h2 className="text-sm font-semibold text-ink95">Add this to your authenticator app</h2>
          <EnrolForm enrolment={enrolment} onConfirm={(c) => void confirm(c)} busy={busy} error={error} confirmLabel="Confirm and continue" />
        </div>
      )}

      {phase === "codes" && answer && <RecoveryCodes codes={answer.recovery_codes} onContinue={() => onSignedIn(answer)} />}

      {phase !== "codes" && (
        <button type="button" onClick={onStartOver} className="text-xs text-ink60 underline hover:text-ink90">
          Start over
        </button>
      )}
    </div>
  )
}
