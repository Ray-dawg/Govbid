"use client"

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react"
import { api, ApiError, getToken, setToken, UNAUTHORIZED_EVENT } from "./api"
import type { LoginResponse, User } from "./types"

type Status = "checking" | "signed_out" | "signed_in"

interface Session {
  status: Status
  user: User | null
  signIn: (email: string, password: string) => Promise<void>
  signOut: () => Promise<void>
  /** why the session ended, if the server ended it (shown on the sign-in screen) */
  notice: string | null
}

const Ctx = createContext<Session | null>(null)

export function useSession(): Session {
  const v = useContext(Ctx)
  if (!v) throw new Error("useSession must be used inside <SessionProvider>")
  return v
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<Status>("checking")
  const [user, setUser] = useState<User | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  // On load: if a token is kept for this tab, ask the server whether it is still good.
  useEffect(() => {
    let alive = true
    if (!getToken()) {
      setStatus("signed_out")
      return
    }
    api
      .get<User>("/auth/me")
      .then((u) => {
        if (!alive) return
        setUser(u)
        setStatus("signed_in")
      })
      .catch((e) => {
        if (!alive) return
        // A 401 already cleared the token. Anything else (server down) leaves it, but we cannot show data.
        setStatus("signed_out")
        setNotice(e instanceof ApiError && e.status !== 401 ? e.detail : null)
      })
    return () => {
      alive = false
    }
  }, [])

  // Any 401 from any request ends the session everywhere at once.
  useEffect(() => {
    const on = () => {
      setUser(null)
      setStatus("signed_out")
      setNotice("Your session has ended. Sign in again.")
    }
    window.addEventListener(UNAUTHORIZED_EVENT, on)
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, on)
  }, [])

  const signIn = useCallback(async (email: string, password: string) => {
    const r = await api.post<LoginResponse>("/auth/login", { email, password })
    setToken(r.access_token)
    setUser(r.user)
    setNotice(null)
    setStatus("signed_in")
  }, [])

  const signOut = useCallback(async () => {
    try {
      await api.post("/auth/logout")
    } catch {
      /* the token is dropped here regardless; the server expires it anyway */
    }
    setToken(null)
    setUser(null)
    setNotice(null)
    setStatus("signed_out")
  }, [])

  const value = useMemo(() => ({ status, user, signIn, signOut, notice }), [status, user, signIn, signOut, notice])
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}
