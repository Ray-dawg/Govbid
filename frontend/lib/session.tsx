"use client"

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react"
import type { ChallengeApi } from "@/components/second-factor"
import { api, ApiError, isSuspended, SUSPENDED_EVENT, UNAUTHORIZED_EVENT } from "./api"
import type { Enrolment, LoginOutcome, LoginResponse, Me, MfaChallenge, Role, TenantRef, User } from "./types"

// The session lives on the server, in an HttpOnly cookie script cannot read. What this module keeps in memory is
// only who the server says is signed in (GET /api/auth/me): no token, nothing written to any browser storage.

type Status = "checking" | "signed_out" | "signed_in"

export interface Session {
  status: Status
  user: User | null
  tenant: TenantRef | null
  /** the server's own sentence when the business is suspended; the whole app then shows the suspended screen */
  suspended: string | null
  /** Sends the password. Resolves signed in, or with `mfa` set when the person must still show (or set up) a second factor. */
  signIn: (email: string, password: string) => Promise<void>
  signOut: () => Promise<void>
  /** why the session ended, if the server ended it (shown on the sign-in screen) */
  notice: string | null
  /** the password was right and no session exists yet: the second step of the sign-in is waiting */
  mfa: MfaChallenge | null
  /** how the second step talks to the server (the sign-in screen hands this to <SecondFactorStep>) */
  factorApi: ChallengeApi<LoginResponse>
  /** the second step finished: the person is in */
  completeSignIn: (answer: LoginResponse) => void
  /** give up on the second step and go back to the password */
  cancelSignIn: () => void
}

/** The three calls of the second step, for the business's door. */
export const businessFactorApi: ChallengeApi<LoginResponse> = {
  verify: (challenge, code) => api.post<LoginResponse>("/auth/mfa/verify", { challenge, code }),
  begin: (challenge) => api.post<Enrolment>("/auth/mfa/challenge/enrol/begin", { challenge }),
  confirm: (challenge, code) =>
    api.post<LoginResponse & { recovery_codes: string[] }>("/auth/mfa/challenge/enrol/confirm", { challenge, code }),
}

export const SessionContext = createContext<Session | null>(null)

export function useSession(): Session {
  const v = useContext(SessionContext)
  if (!v) throw new Error("useSession must be used inside <SessionProvider>")
  return v
}

export interface RoleInfo {
  role: Role | null
  /** viewer: may read, may not change anything */
  isViewer: boolean
  /** approver or owner: may work bids, approve and reject, edit drafts, upload documents, confirm or cancel submissions */
  canWork: boolean
  /** owner only: controls, verifying facts and rates, team, mailboxes, settings, support access, export */
  isOwner: boolean
  /** may open the final send gate (an owner, or a person the owner gave the release permission to by name) */
  canRelease: boolean
}

/** What the signed-in person's role allows. The server enforces the same rules; this only keeps people from clicking what will be refused. */
export function useRole(): RoleInfo {
  const { user } = useSession()
  const role = user?.role ?? null
  return {
    role,
    isViewer: role === "viewer",
    canWork: role === "approver" || role === "owner",
    isOwner: role === "owner",
    canRelease: role === "owner" || (role === "approver" && user?.can_release === true),
  }
}

export const VIEWER_REASON = "Your role is viewer: you can read but not change anything."
export const APPROVER_REASON = "An approver or owner is needed to do this."
export const OWNER_REASON = "Only an owner can do this."
export const RELEASE_REASON = "Releasing a bid needs the owner, or a person the owner has given the release permission."

export function SessionProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<Status>("checking")
  const [user, setUser] = useState<User | null>(null)
  const [tenant, setTenant] = useState<TenantRef | null>(null)
  const [suspended, setSuspended] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [mfa, setMfa] = useState<MfaChallenge | null>(null)
  const statusRef = useRef<Status>("checking")
  const setBoth = useCallback((s: Status) => {
    statusRef.current = s
    setStatus(s)
  }, [])

  // On load: the cookie is invisible to script, so ask the server who (if anyone) is signed in.
  useEffect(() => {
    let alive = true
    api
      .get<Me>("/auth/me")
      .then((me) => {
        if (!alive) return
        setUser({ id: me.id, email: me.email, role: me.role, can_release: me.can_release })
        setTenant(me.tenant)
        setBoth("signed_in")
      })
      .catch((e) => {
        if (!alive) return
        if (isSuspended(e)) {
          // A session exists but the business is suspended: say so, with a way to sign out.
          setSuspended((e as ApiError).detail)
          setBoth("signed_in")
          return
        }
        setBoth("signed_out")
        // 401 just means nobody is signed in. Anything else (server down) is worth saying: we cannot show data.
        setNotice(e instanceof ApiError && e.status !== 401 ? e.detail : null)
      })
    return () => {
      alive = false
    }
  }, [setBoth])

  // Any 401 from any request ends the session everywhere at once.
  useEffect(() => {
    const on = () => {
      setUser(null)
      setTenant(null)
      setSuspended(null)
      setMfa(null)
      setBoth("signed_out")
      setNotice("Your session has ended. Sign in again.")
    }
    window.addEventListener(UNAUTHORIZED_EVENT, on)
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, on)
  }, [setBoth])

  // A suspended business is refused everywhere; the whole app then shows that, in the server's words.
  useEffect(() => {
    const on = (e: Event) => {
      if (statusRef.current !== "signed_in") return
      const d = (e as CustomEvent<string>).detail
      setSuspended(typeof d === "string" && d ? d : "This business is suspended. Contact the platform operator.")
    }
    window.addEventListener(SUSPENDED_EVENT, on)
    return () => window.removeEventListener(SUSPENDED_EVENT, on)
  }, [])

  const completeSignIn = useCallback(
    (r: LoginResponse) => {
      setMfa(null)
      setUser(r.user)
      setTenant(r.tenant)
      setSuspended(null)
      setNotice(null)
      setBoth("signed_in")
    },
    [setBoth],
  )

  const signIn = useCallback(
    async (email: string, password: string) => {
      const r = await api.post<LoginOutcome>("/auth/login", { email, password })
      if ("mfa" in r) {
        // The password was right but nobody is signed in yet: the second step is next.
        setNotice(null)
        setMfa(r.mfa)
        return
      }
      completeSignIn(r)
    },
    [completeSignIn],
  )

  const cancelSignIn = useCallback(() => setMfa(null), [])

  const signOut = useCallback(async () => {
    let note: string | null = null
    try {
      await api.post("/auth/logout")
    } catch (e) {
      // The session cookie can only be cleared by the server. If it did not answer, say so rather than pretend.
      if (!(e instanceof ApiError && e.status === 401)) {
        note = `Signed out here, but the server did not confirm it (${e instanceof Error ? e.message : "no answer"}). Close this browser window if you are on a shared computer.`
      }
    }
    setUser(null)
    setTenant(null)
    setSuspended(null)
    setNotice(note)
    setBoth("signed_out")
  }, [setBoth])

  const value = useMemo<Session>(
    () => ({ status, user, tenant, suspended, signIn, signOut, notice, mfa, factorApi: businessFactorApi, completeSignIn, cancelSignIn }),
    [status, user, tenant, suspended, signIn, signOut, notice, mfa, completeSignIn, cancelSignIn],
  )
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>
}
