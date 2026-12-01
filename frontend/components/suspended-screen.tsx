"use client"

import { Button } from "@/components/ui/button"
import { useSession } from "@/lib/session"

/**
 * Shown for the whole app when the server says this business is suspended. It is not an empty screen: it says
 * what happened, in the server's own words, and offers the one thing that still works, which is signing out.
 */
export function SuspendedScreen() {
  const { suspended, tenant, user, signOut } = useSession()
  return (
    <main className="flex min-h-screen items-center justify-center bg-ink00 p-6">
      <div role="alert" className="w-full max-w-md rounded-lg border border-warn/40 bg-card p-6">
        <h1 className="mb-1 text-base font-semibold text-ink95">{tenant ? `${tenant.name} is suspended` : "This business is suspended"}</h1>
        <p className="mb-4 text-sm text-ink80">{suspended}</p>
        <p className="mb-5 text-xs text-ink60">
          Nothing runs and nothing is sent while a business is suspended. Your bids and records are kept as they are.
          {user ? ` You are signed in as ${user.email}.` : ""}
        </p>
        <Button variant="outline" onClick={() => void signOut()}>
          Sign out
        </Button>
      </div>
    </main>
  )
}
