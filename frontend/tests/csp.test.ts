import { NextRequest } from "next/server"
import { describe, expect, it } from "vitest"
import { buildCsp, newNonce } from "@/lib/csp"
import { config, proxy } from "@/proxy"

// The page's Content-Security-Policy: scripts run only with this request's one-time nonce, and nothing that
// is written into the page as inline script can run. (The real browser check is in the end-to-end suite.)

function scriptSrc(csp: string): string {
  return csp.split("; ").find((d) => d.startsWith("script-src ")) ?? ""
}

describe("the policy", () => {
  it("lets scripts run only with the request's nonce, in production", () => {
    const csp = buildCsp("abc123", false)
    const s = scriptSrc(csp)
    expect(s).toContain("'nonce-abc123'")
    expect(s).toContain("'self'")
    expect(s).not.toContain("unsafe-inline")
    expect(s).not.toContain("unsafe-eval")
    expect(csp).not.toMatch(/script-src[^;]*\*/) // no wildcard source
    expect(csp).toContain("object-src 'none'")
    expect(csp).toContain("frame-ancestors 'none'")
    expect(csp).toContain("base-uri 'self'")
    expect(csp).toContain("form-action 'self'")
    expect(csp).toContain("connect-src 'self'")
    expect(csp).not.toContain("ws:")
  })

  it("never allows inline scripts, even in development", () => {
    const dev = buildCsp("abc123", true)
    expect(scriptSrc(dev)).not.toContain("unsafe-inline")
    expect(scriptSrc(dev)).toContain("'unsafe-eval'") // React's debugging, development only
    expect(dev).toContain("ws:") // the hot-reload socket
  })

  it("makes a different, unguessable nonce every time", () => {
    const seen = new Set(Array.from({ length: 200 }, () => newNonce()))
    expect(seen.size).toBe(200)
    for (const n of seen) expect(n).toMatch(/^[A-Za-z0-9+/]{22}==$/) // 128 bits, base64
  })
})

describe("the proxy", () => {
  it("sets the policy on the response and hands the same nonce to the page through the request", () => {
    const res = proxy(new NextRequest("http://localhost/"))
    const csp = res.headers.get("content-security-policy") ?? ""
    const nonce = /'nonce-([^']+)'/.exec(scriptSrc(csp))?.[1]
    expect(nonce).toBeTruthy()
    // NextResponse.next({ request }) carries the overridden request headers in x-middleware-request-*
    expect(res.headers.get("x-middleware-request-x-nonce")).toBe(nonce)
    expect(res.headers.get("x-middleware-request-content-security-policy")).toBe(csp)
  })

  it("uses a new nonce for every request", () => {
    const a = proxy(new NextRequest("http://localhost/")).headers.get("content-security-policy")
    const b = proxy(new NextRequest("http://localhost/")).headers.get("content-security-policy")
    expect(a).not.toBe(b)
  })

  it("replaces anything a client tried to send in its own CSP or nonce header", () => {
    const req = new NextRequest("http://localhost/", {
      headers: { "x-nonce": "attacker", "content-security-policy": "script-src *" },
    })
    const res = proxy(req)
    expect(res.headers.get("x-middleware-request-x-nonce")).not.toBe("attacker")
    expect(res.headers.get("content-security-policy")).not.toContain("*")
  })

  it("covers pages and leaves the API proxy and static files alone", () => {
    const source = (config.matcher[0] as { source: string }).source
    const re = new RegExp(`^${source}$`)
    expect(re.test("/")).toBe(true)
    expect(re.test("/platform")).toBe(true)
    expect(re.test("/api/bids")).toBe(false)
    expect(re.test("/_next/static/chunk.js")).toBe(false)
  })
})
