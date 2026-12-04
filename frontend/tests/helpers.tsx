import type { ReactNode } from "react"
import { businessFactorApi, SessionContext, type Session } from "@/lib/session"
import type { Role } from "@/lib/types"

// A fixed signed-in session for component tests. The HTTP boundary is still faked per test; this only says who
// is signed in (so role gating can be exercised) without a round trip.

export function fakeSession(role: Role | null = "owner", over: Partial<Session> = {}): Session {
  return {
    status: role ? "signed_in" : "signed_out",
    user: role ? { id: "u1", email: `${role}@example.test`, role } : null,
    tenant: role ? { id: "t1", slug: "acme", name: "Acme Ltd", status: "active" } : null,
    suspended: null,
    signIn: async () => {},
    signOut: async () => {},
    notice: null,
    mfa: null,
    factorApi: businessFactorApi,
    completeSignIn: () => {},
    cancelSignIn: () => {},
    ...over,
  }
}

/** An approver whom the owner has given the release permission to, by name: may open the final send gate. */
export function releaserWrapper() {
  const base = fakeSession("approver")
  return sessionWrapper("approver", { user: { ...base.user!, can_release: true } })
}

export function sessionWrapper(role: Role | null = "owner", over: Partial<Session> = {}) {
  const value = fakeSession(role, over)
  return function Wrapper({ children }: { children: ReactNode }) {
    return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>
  }
}

/** A Response with a JSON body, as the fetch fake returns it. */
export const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status })

/** Set the readable CSRF cookie the server would have set at sign-in. */
export function setCsrfCookie(value: string | null) {
  document.cookie = value === null ? "govbid_csrf=; Max-Age=0; path=/" : `govbid_csrf=${value}; path=/`
}

// ------------------------------------------------------------------------------------------ fetch fake

export interface Call {
  method: string
  url: string
  body: any
  headers: Record<string, string>
}
type Answer = [number, unknown]
type Route = Answer | ((call: Call) => Answer)

/**
 * Fake the HTTP boundary. Keys are "METHOD /api/path" (query string included when the call has one). A call with
 * no route is answered 599 with a loud detail, so a screen that asks for something unexpected fails visibly.
 */
export function fakeFetch(routes: Record<string, Route>) {
  const calls: Call[] = []
  const impl = (input: unknown, init: RequestInit = {}) => {
    const method = (init.method ?? "GET").toUpperCase()
    const url = String(input)
    let body: any = undefined
    if (typeof init.body === "string") body = JSON.parse(init.body)
    const call: Call = { method, url, body, headers: (init.headers ?? {}) as Record<string, string> }
    calls.push(call)
    const route = routes[`${method} ${url}`] ?? routes[`${method} ${url.split("?")[0]}`]
    if (!route) return Promise.resolve(new Response(JSON.stringify({ detail: `no fake for ${method} ${url}` }), { status: 599 }))
    const [status, resBody] = typeof route === "function" ? route(call) : route
    return Promise.resolve(new Response(JSON.stringify(resBody), { status }))
  }
  return { impl, calls }
}
