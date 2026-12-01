import { render } from "@testing-library/react"
import { vi } from "vitest"
import { PlatformApp } from "@/components/platform/app"
import type { PlatformStaff, Tenant } from "@/lib/platform-api"

// A fake of the server for the platform tests: the HTTP boundary is faked, nothing else. Every request is
// recorded with its method, path, query, headers and parsed body so a test can say exactly what was sent.

export interface Call {
  method: string
  path: string
  query: URLSearchParams
  headers: Record<string, string>
  body: unknown
  init: RequestInit
}

export type Reply = { status: number; body?: unknown }
export type Handler = Reply | ((call: Call) => Reply | Promise<Reply>)

export class FakeServer {
  calls: Call[] = []
  unmatched: string[] = []
  constructor(public routes: Record<string, Handler>) {}

  install() {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
        const url = new URL(String(input), "http://localhost")
        const method = (init.method ?? "GET").toUpperCase()
        const path = url.pathname.replace(/^\/api/, "")
        const call: Call = {
          method,
          path,
          query: url.searchParams,
          headers: { ...((init.headers as Record<string, string>) ?? {}) },
          body: typeof init.body === "string" ? JSON.parse(init.body) : undefined,
          init,
        }
        this.calls.push(call)
        const handler = this.routes[`${method} ${path}`]
        if (!handler) {
          this.unmatched.push(`${method} ${path}`)
          return new Response(JSON.stringify({ detail: `no fake route for ${method} ${path}` }), { status: 404 })
        }
        const reply = typeof handler === "function" ? await handler(call) : handler
        return new Response(reply.body === undefined ? "" : JSON.stringify(reply.body), { status: reply.status })
      }),
    )
    return this
  }

  /** Requests that match, in order. */
  to(method: string, path: string): Call[] {
    return this.calls.filter((c) => c.method === method && c.path === path)
  }
}

export const STAFF: PlatformStaff = { id: "staff-1", email: "ops@platform.test" }

export function tenant(over: Partial<Tenant> = {}): Tenant {
  return {
    id: "t-1",
    slug: "acme",
    name: "Acme Ltd",
    status: "active",
    suspended_at: null,
    suspended_reason: null,
    created_at: "2026-01-05T12:00:00Z",
    created_by: "ops@platform.test",
    ...over,
  }
}

export const T1 = tenant()
export const T2 = tenant({ id: "t-2", slug: "birch", name: "Birch Inc" })

/** A server where the staff member is already signed in, plus whatever routes the test adds. */
export function signedIn(routes: Record<string, Handler> = {}): FakeServer {
  return new FakeServer({
    "GET /platform/auth/me": { status: 200, body: STAFF },
    "GET /platform/tenants": { status: 200, body: { tenants: [T1, T2] } },
    ...routes,
  }).install()
}

/** Show the whole platform area at a hash route. */
export function showPlatform(hash = "#/tenants") {
  window.location.hash = hash
  return render(<PlatformApp />)
}

export function setCsrfCookie(value: string | null) {
  document.cookie = value === null ? "govbid_platform_csrf=; max-age=0; path=/" : `govbid_platform_csrf=${value}; path=/`
}
