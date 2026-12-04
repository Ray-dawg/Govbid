"use client"

import { useState, type FormEvent } from "react"
import { ErrorNote, Note } from "@/components/kit"
import { SecondFactorStep } from "@/components/second-factor"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { usePlatformAction } from "./hooks"
import { usePlatformSession } from "./session"

/** Sign-in for platform staff. A different account from any business's users; it opens nothing in the tenant app. */
export function PlatformSignIn() {
  const { signIn, notice, mfa, factorApi, completeSignIn, cancelSignIn } = usePlatformSession()
  const [email, setEmail] = useState("")
  const [password, setPassword] = useState("")
  const login = usePlatformAction(signIn)

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    await login.run(email.trim(), password)
  }

  // The password was right, but nobody is signed in until the second step is done (every member of the staff has one).
  if (mfa) {
    return (
      <main className="flex flex-1 items-center justify-center p-6">
        <div className="w-full max-w-sm rounded-lg border border-ink15 bg-card p-6" aria-labelledby="platform-login-title">
          <h1 id="platform-login-title" className="mb-4 text-base font-semibold text-ink95">
            Platform staff sign-in
          </h1>
          <SecondFactorStep
            kind={mfa.kind}
            challenge={mfa.challenge}
            api={factorApi}
            onSignedIn={completeSignIn}
            onStartOver={() => {
              setPassword("")
              cancelSignIn()
            }}
          />
        </div>
      </main>
    )
  }

  return (
    <main className="flex flex-1 items-center justify-center p-6">
      <form onSubmit={submit} className="w-full max-w-sm rounded-lg border border-ink15 bg-card p-6" aria-labelledby="platform-login-title">
        <h1 id="platform-login-title" className="text-base font-semibold text-ink95">
          Platform staff sign-in
        </h1>
        <p className="mb-5 mt-1 text-xs text-ink60">This is not a business&apos;s bid desk. Business users sign in at the main address.</p>

        {notice && <Note tone="accent" className="mb-4">{notice}</Note>}

        <div className="mb-3 grid gap-1.5">
          <Label htmlFor="platform-email">Email</Label>
          <Input id="platform-email" type="email" autoComplete="username" autoFocus required value={email} onChange={(e) => setEmail(e.target.value)} />
        </div>
        <div className="mb-4 grid gap-1.5">
          <Label htmlFor="platform-password">Password</Label>
          <Input id="platform-password" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        </div>

        {login.error && (
          <ErrorNote
            className="mb-4"
            error={login.error.status === 429 ? "Too many attempts. Wait a minute and try again." : login.error.message}
          />
        )}

        <Button type="submit" className="w-full" disabled={login.busy || !email || !password}>
          {login.busy ? "Signing in…" : "Sign in"}
        </Button>
      </form>
    </main>
  )
}
