"use client"

import { useCallback, useEffect, useState, type FormEvent } from "react"
import { ErrorNote, Loading, Note, Panel, Pill } from "@/components/kit"
import { EnrolForm, RecoveryCodes, sayWhy } from "@/components/second-factor"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import type { Enrolment, SecondFactorState } from "@/lib/types"

// A person's own second factor: whether it is set up, replacing the authenticator (a new phone), and new recovery codes.
// The business's Settings and the platform area each give this the calls for their own server.

export interface SecurityApi {
  status: () => Promise<SecondFactorState | undefined>
  /** `code`: from the CURRENT authenticator, needed only to replace one that is already set up */
  begin: (code?: string) => Promise<Enrolment>
  confirm: (code: string) => Promise<{ recovery_codes: string[] }>
  newCodes: (code: string) => Promise<{ recovery_codes: string[] }>
}

type Mode =
  | { kind: "idle" }
  | { kind: "key"; enrolment: Enrolment }
  | { kind: "ask-code"; for: "recovery" | "replace" }
  | { kind: "codes"; codes: string[]; title: string }

export function SecurityPanel({ api, canChange = true, who }: { api: SecurityApi; canChange?: boolean; who: "you" | "staff" }) {
  const [state, setState] = useState<SecondFactorState | null | undefined>(undefined) // undefined: loading
  const [loadError, setLoadError] = useState<string | null>(null)
  const [mode, setMode] = useState<Mode>({ kind: "idle" })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [code, setCode] = useState("")

  const [reloads, setReloads] = useState(0)
  const load = useCallback(async () => setReloads((n) => n + 1), [])

  // State is set in the answer's callback, never synchronously in the effect body.
  useEffect(() => {
    let alive = true
    api
      .status()
      .then((s) => {
        if (!alive) return
        setState(s ?? null)
        setLoadError(null)
      })
      .catch((e) => {
        if (alive) setLoadError(sayWhy(e))
      })
    return () => {
      alive = false
    }
  }, [api, reloads])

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

  const begin = async (current?: string) => {
    const got = await guarded(() => api.begin(current))
    if (got) {
      setCode("")
      setMode({ kind: "key", enrolment: got })
    }
  }
  const confirm = async (typed: string) => {
    const got = await guarded(() => api.confirm(typed))
    if (got) {
      setMode({ kind: "codes", codes: got.recovery_codes, title: "Your authenticator is replaced" })
      await load()
    }
  }
  // Changing the factor, or getting new recovery codes, asks for a code from the CURRENT authenticator now: a session that
  // showed one when it was made is not enough.
  const askedCode = async (e: FormEvent) => {
    e.preventDefault()
    if (mode.kind !== "ask-code") return
    if (mode.for === "replace") {
      await begin(code.trim())
      return
    }
    const got = await guarded(() => api.newCodes(code.trim()))
    if (got) {
      setCode("")
      setMode({ kind: "codes", codes: got.recovery_codes, title: "New recovery codes" })
      await load()
    }
  }

  const left = state?.recovery_codes_left ?? 0
  return (
    <Panel title="Second factor (authenticator app)">
      {state === undefined && !loadError && <Loading label="Loading your security settings" />}
      {loadError && <ErrorNote error={loadError} onRetry={() => void load()} />}
      {state === null && <Note tone="muted">The server did not say whether a second factor is set up.</Note>}
      {state && (
        <div className="space-y-4">
          <dl className="grid gap-2 text-[13px] sm:grid-cols-3">
            <div>
              <dt className="text-xs text-ink60">Authenticator</dt>
              <dd>
                <Pill tone={state.enrolled ? "ok" : "warn"}>{state.enrolled ? "Set up" : "Not set up"}</Pill>
              </dd>
            </div>
            <div>
              <dt className="text-xs text-ink60">For {who === "staff" ? "platform staff" : "your role"}</dt>
              <dd>
                <Pill tone={state.required ? "accent" : "muted"}>{state.required ? "Required" : "Optional"}</Pill>
              </dd>
            </div>
            <div>
              <dt className="text-xs text-ink60">Recovery codes left</dt>
              <dd className="text-ink95">{state.enrolled ? left : "None yet"}</dd>
            </div>
          </dl>

          {state.enrolled && left <= 3 && (
            <Note tone="warn">
              {left === 0 ? "You have no recovery codes left." : `You have only ${left} recovery code${left === 1 ? "" : "s"} left.`} Get new ones below, so that losing your phone does not lock you out.
            </Note>
          )}
          {state.required && (
            <Note tone="muted">
              If you lose your phone and your recovery codes, you cannot sign in. {who === "staff" ? "Only the person who runs the service, at the server, can get you back in." : "Another owner of this business can reset it for you; if you are the only owner, only the person who runs the service can, after confirming who you are."} Platform support access cannot do it.
            </Note>
          )}

          {!canChange && <Note tone="muted">Your role can read this but not change it.</Note>}

          {canChange && mode.kind === "idle" && (
            <div className="flex flex-wrap gap-2">
              <Button
                type="button"
                variant="outline"
                disabled={busy}
                onClick={() => (state.enrolled ? setMode({ kind: "ask-code", for: "replace" }) : void begin())}
              >
                {state.enrolled ? "Replace my authenticator" : "Set up an authenticator"}
              </Button>
              {state.enrolled && (
                <Button type="button" variant="outline" disabled={busy} onClick={() => setMode({ kind: "ask-code", for: "recovery" })}>
                  Get new recovery codes
                </Button>
              )}
            </div>
          )}

          {mode.kind === "key" && (
            <div className="space-y-3 rounded-md border border-ink15 p-4">
              <h3 className="text-sm font-semibold text-ink95">{state.enrolled ? "Add the new authenticator" : "Add this to your authenticator app"}</h3>
              <EnrolForm enrolment={mode.enrolment} onConfirm={(c) => void confirm(c)} busy={busy} error={error} confirmLabel={state.enrolled ? "Replace it" : "Turn it on"} />
              <button type="button" className="text-xs text-ink60 underline hover:text-ink90" onClick={() => { setMode({ kind: "idle" }); setError(null) }}>
                Cancel
              </button>
            </div>
          )}

          {mode.kind === "ask-code" && (
            <form onSubmit={askedCode} className="space-y-3 rounded-md border border-ink15 p-4">
              <p className="text-xs leading-relaxed text-ink70">
                {mode.for === "replace"
                  ? "Enter the 6-digit code from the authenticator you are replacing, to confirm it is you. Then you will add the new one; the old one stops working once the new one is confirmed."
                  : "New codes replace all the old ones, which stop working. Enter the 6-digit code from your authenticator app to confirm it is you."}
              </p>
              <div className="grid max-w-xs gap-1.5">
                <Label htmlFor="newcodes-code">6-digit code</Label>
                <Input id="newcodes-code" inputMode="numeric" autoComplete="one-time-code" autoFocus required maxLength={12} value={code} onChange={(e) => setCode(e.target.value)} />
              </div>
              {error && <ErrorNote error={error} />}
              <div className="flex gap-2">
                <Button type="submit" disabled={busy || !code.trim()}>
                  {busy ? "Checking…" : mode.for === "replace" ? "Continue" : "Get new codes"}
                </Button>
                <Button type="button" variant="outline" onClick={() => { setMode({ kind: "idle" }); setError(null); setCode("") }}>
                  Cancel
                </Button>
              </div>
            </form>
          )}

          {mode.kind === "codes" && (
            <div className="rounded-md border border-ink15 p-4">
              <p className="mb-2 text-sm font-medium text-ink95">{mode.title}</p>
              <RecoveryCodes codes={mode.codes} continueLabel="Done" onContinue={() => setMode({ kind: "idle" })} />
            </div>
          )}

          {mode.kind === "idle" && error && <ErrorNote error={error} />}
        </div>
      )}
    </Panel>
  )
}
