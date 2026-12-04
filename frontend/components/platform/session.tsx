"use client"

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react"
import type { ChallengeApi } from "@/components/second-factor"
import {
  PLATFORM_UNAUTHORIZED_EVENT,
  PlatformError,
  platformApi,
  type LoginAnswer,
  type PlatformMfaChallenge,
  type PlatformStaff,
} from "@/lib/platform-api"

// The platform staff session. It holds who is signed in (from the server) and nothing secret: the credential
// is an HttpOnly cookie this code cannot read, and no token is written to sessionStorage or localStorage.
// It shares nothing with the tenant app's session.

type Status = "checking" | "signed_out" | "signed_in" | "unavailable"

interface PlatformSession {
  status: Status
  staff: PlatformStaff | null
  /** why the sign-in screen is showing, when it is not just "not signed in yet" */
  notice: string | null
  /** the start-up check could not reach the server: not the same as signed out */
  problem: PlatformError | null
  /** Sends the password. Resolves signed in, or with `mfa` set: every member of the staff must show a second factor. */
  signIn: (email: string, password: string) => Promise<void>
  signOut: () => Promise<void>
  recheck: () => Promise<void>
  /** the password was right and no session exists yet: the second step is waiting */
  mfa: PlatformMfaChallenge | null
  factorApi: ChallengeApi<LoginAnswer>
  completeSignIn: (answer: LoginAnswer) => void
  cancelSignIn: () => void
}

/** The three calls of the second step, for the platform's door. */
export const platformFactorApi: ChallengeApi<LoginAnswer> = {
  verify: (challenge, code) => platformApi.mfaVerify(challenge, code),
  begin: (challenge) => platformApi.mfaEnrolBegin(challenge),
  confirm: (challenge, code) => platformApi.mfaEnrolConfirm(challenge, code),
}

const Ctx = createContext<PlatformSession | null>(null)

export function PlatformSessionProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<Status>("checking")
  const [staff, setStaff] = useState<PlatformStaff | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [problem, setProblem] = useState<PlatformError | null>(null)
  const [mfa, setMfa] = useState<PlatformMfaChallenge | null>(null)

  const recheck = useCallback(async () => {
    setStatus("checking")
    setProblem(null)
    try {
      const me = await platformApi.me()
      setStaff(me)
      setStatus("signed_in")
    } catch (e) {
      if (e instanceof PlatformError && e.status === 401) {
        setStaff(null)
        setStatus("signed_out")
      } else {
        // Could not tell. Do not show the screens and do not pretend to be signed out either.
        setProblem(e instanceof PlatformError ? e : new PlatformError(0, "Something went wrong."))
        setStatus("unavailable")
      }
    }
  }, [])

  useEffect(() => {
    void recheck()
  }, [recheck])

  useEffect(() => {
    const onEnded = () => {
      setStaff(null)
      setMfa(null)
      setNotice("Your platform session has ended. Sign in again.")
      setStatus("signed_out")
    }
    window.addEventListener(PLATFORM_UNAUTHORIZED_EVENT, onEnded)
    return () => window.removeEventListener(PLATFORM_UNAUTHORIZED_EVENT, onEnded)
  }, [])

  const completeSignIn = useCallback((answer: LoginAnswer) => {
    setMfa(null)
    setStaff(answer.staff) // only who they are; the csrf_token in the answer is ignored (the cookie is the source)
    setNotice(null)
    setStatus("signed_in")
  }, [])

  const signIn = useCallback(
    async (email: string, password: string) => {
      const answer = await platformApi.login(email, password) // throws the server's own words on failure
      if ("mfa" in answer) {
        setNotice(null)
        setMfa(answer.mfa) // the password was right; nobody is signed in until the second step is done
        return
      }
      completeSignIn(answer)
    },
    [completeSignIn],
  )

  const cancelSignIn = useCallback(() => setMfa(null), [])

  const signOut = useCallback(async () => {
    await platformApi.logout() // if the server did not confirm, stay signed in and say why
    setStaff(null)
    setNotice("You have signed out of platform administration.")
    setStatus("signed_out")
  }, [])

  const value = useMemo(
    () => ({ status, staff, notice, problem, signIn, signOut, recheck, mfa, factorApi: platformFactorApi, completeSignIn, cancelSignIn }),
    [status, staff, notice, problem, signIn, signOut, recheck, mfa, completeSignIn, cancelSignIn],
  )
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export function usePlatformSession(): PlatformSession {
  const v = useContext(Ctx)
  if (!v) throw new Error("usePlatformSession must be used inside PlatformSessionProvider")
  return v
}
