"use client"

import { useState, type FormEvent } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { ErrorNote, Note } from "@/components/kit"
import { useAction } from "@/lib/use-api"
import { useSession } from "@/lib/session"

export function LoginScreen() {
  const { signIn, notice } = useSession()
  const [email, setEmail] = useState("")
  const [password, setPassword] = useState("")
  const login = useAction(signIn)

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    await login.run(email.trim(), password)
  }

  return (
    <main className="flex min-h-screen items-center justify-center bg-ink00 p-6">
      <form onSubmit={submit} className="w-full max-w-sm rounded-lg border border-ink15 bg-card p-6" aria-labelledby="login-title">
        <div className="mb-5 flex items-center gap-3">
          <span className="flex size-8 items-center justify-center rounded-full bg-accent text-sm font-bold text-white">G</span>
          <div>
            <h1 id="login-title" className="text-base font-semibold text-ink95">GovBid AI</h1>
            <p className="text-xs text-ink60">Sign in to continue</p>
          </div>
        </div>

        {notice && <Note tone="accent" className="mb-4">{notice}</Note>}

        <div className="mb-3 grid gap-1.5">
          <Label htmlFor="email">Email</Label>
          <Input id="email" type="email" autoComplete="username" autoFocus required value={email} onChange={(e) => setEmail(e.target.value)} />
        </div>
        <div className="mb-4 grid gap-1.5">
          <Label htmlFor="password">Password</Label>
          <Input id="password" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        </div>

        {login.error && (
          <ErrorNote
            className="mb-4"
            error={
              login.error.status === 429
                ? "Too many attempts. Wait a minute and try again."
                : login.error.status === 401
                  ? "That email and password do not match, or the account is temporarily locked after repeated failures."
                  : login.error.message
            }
          />
        )}

        <Button type="submit" className="w-full" disabled={login.busy || !email || !password}>
          {login.busy ? "Signing in…" : "Sign in"}
        </Button>
        <p className="mt-4 text-[11px] leading-relaxed text-ink50">
          This system prepares bids for people to approve. Nothing is sent while dry-run is on. With dry-run off, a bid is sent only after your final approval (or under an unattended-release rule you set yourself in Controls).
        </p>
      </form>
    </main>
  )
}
