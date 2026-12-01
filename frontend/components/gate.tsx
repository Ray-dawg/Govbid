"use client"

import type { ReactNode } from "react"
import { Loading } from "@/components/kit"
import { LoginScreen } from "@/components/login"
import { SuspendedScreen } from "@/components/suspended-screen"
import { useSession } from "@/lib/session"
import { SystemProvider } from "@/lib/system"

/**
 * What the person sees before the app proper: a check of the session, the sign-in screen, the suspended screen,
 * or (signed in and not suspended) the app itself.
 */
export function Gate({ children }: { children: ReactNode }) {
  const { status, suspended } = useSession()
  if (status === "checking") {
    return (
      <div className="flex h-screen items-center justify-center bg-ink00">
        <Loading label="Checking your session" />
      </div>
    )
  }
  if (status === "signed_out") return <LoginScreen />
  if (suspended) return <SuspendedScreen />
  return <SystemProvider>{children}</SystemProvider>
}
