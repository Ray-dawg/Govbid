import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { PLATFORM_UNAUTHORIZED_EVENT, PlatformError, platformApi, readCookie } from "@/lib/platform-api"
import { FakeServer, setCsrfCookie } from "./platform-fake"

// The platform client's rules: the session is a cookie the page cannot read, changes carry the CSRF header,
// reads do not, nothing is an Authorization header, and nothing is kept in JavaScript storage.

describe("platform api client", () => {
  beforeEach(() => setCsrfCookie("csrf-abc"))
  afterEach(() => {
    setCsrfCookie(null)
    vi.unstubAllGlobals()
  })

  it("sends the CSRF header on every change and on no read", async () => {
    const server = new FakeServer({
      "GET /platform/tenants": { status: 200, body: { tenants: [] } },
      "POST /platform/tenants": { status: 201, body: { tenant: {} } },
      "POST /platform/tenants/t-1/suspend": { status: 200, body: { tenant: {} } },
      "POST /platform/tenants/t-1/resume": { status: 200, body: { tenant: {} } },
      "PUT /platform/controls": { status: 200, body: { controls: {} } },
      "POST /platform/ingestion/runs": { status: 202, body: { started: true, feed: "open" } },
      "POST /platform/auth/logout": { status: 200, body: {} },
      "GET /platform/health": { status: 200, body: { tenants: [] } },
      "GET /platform/usage": { status: 200, body: { since: "x", usage: [] } },
    }).install()

    await platformApi.listTenants()
    await platformApi.health()
    await platformApi.usage(7)
    await platformApi.createTenant({ slug: "ab", name: "AB" })
    await platformApi.suspendTenant("t-1", "unpaid")
    await platformApi.resumeTenant("t-1")
    await platformApi.updateControls({ kill_switch: true })
    await platformApi.startIngestion("open")
    await platformApi.logout()

    for (const c of server.calls) {
      if (c.method === "GET") expect(c.headers).not.toHaveProperty("X-CSRF-Token")
      else expect(c.headers["X-CSRF-Token"]).toBe("csrf-abc")
    }
    expect(server.calls.filter((c) => c.method !== "GET")).toHaveLength(6)
  })

  it("never sends an Authorization header and always sends the session cookie (same-origin)", async () => {
    const server = new FakeServer({
      "GET /platform/auth/me": { status: 200, body: { id: "s", email: "e@x.test" } },
      "POST /platform/auth/login": { status: 200, body: { expires_at: "x", csrf_token: "from-body", staff: { id: "s", email: "e@x.test" } } },
    }).install()
    await platformApi.me()
    await platformApi.login("e@x.test", "pw")
    for (const c of server.calls) {
      expect(Object.keys(c.headers).map((k) => k.toLowerCase())).not.toContain("authorization")
      expect(c.init.credentials).toBe("same-origin")
    }
  })

  it("keeps nothing in sessionStorage or localStorage after signing in, and ignores the csrf_token in the answer", async () => {
    setCsrfCookie(null)
    new FakeServer({
      "POST /platform/auth/login": { status: 200, body: { expires_at: "x", csrf_token: "from-body", staff: { id: "s", email: "e@x.test" } } },
    }).install()
    await platformApi.login("e@x.test", "pw")
    expect(window.sessionStorage.length).toBe(0)
    expect(window.localStorage.length).toBe(0)
    expect(readCookie("govbid_platform_csrf")).toBeNull() // the client does not write cookies either
  })

  it("does not invent a CSRF token when the cookie is absent", async () => {
    setCsrfCookie(null)
    const server = new FakeServer({ "POST /platform/auth/logout": { status: 403, body: { detail: "CSRF token missing" } } }).install()
    await expect(platformApi.logout()).rejects.toMatchObject({ status: 403, detail: "CSRF token missing" })
    expect(server.calls[0].headers).not.toHaveProperty("X-CSRF-Token")
  })

  it("puts the period in the query and keeps only the fields that were given", async () => {
    const server = new FakeServer({
      "GET /platform/usage": { status: 200, body: { since: "x", usage: [] } },
      "GET /platform/audit": { status: 200, body: { events: [], count: 0 } },
    }).install()
    await platformApi.usage(30)
    await platformApi.audit({ limit: 50, offset: 100 })
    await platformApi.audit({ limit: 50, offset: 0, tenant_id: "t-1" })
    expect(server.calls[0].query.get("days")).toBe("30")
    expect(server.calls[1].query.get("offset")).toBe("100")
    expect(server.calls[1].query.has("tenant_id")).toBe(false)
    expect(server.calls[2].query.get("tenant_id")).toBe("t-1")
  })

  it("tells the page the session ended on a 401, but not for a wrong password or the start-up check", async () => {
    const ended = vi.fn()
    window.addEventListener(PLATFORM_UNAUTHORIZED_EVENT, ended)
    new FakeServer({
      "POST /platform/auth/login": { status: 401, body: { detail: "Invalid email or password" } },
      "GET /platform/auth/me": { status: 401, body: { detail: "Not authenticated" } },
      "GET /platform/tenants": { status: 401, body: { detail: "Not authenticated" } },
    }).install()
    await expect(platformApi.login("a@b.test", "x")).rejects.toThrow("Invalid email or password")
    await expect(platformApi.me()).rejects.toBeInstanceOf(PlatformError)
    expect(ended).not.toHaveBeenCalled()
    await expect(platformApi.listTenants()).rejects.toMatchObject({ status: 401 })
    expect(ended).toHaveBeenCalledTimes(1)
    window.removeEventListener(PLATFORM_UNAUTHORIZED_EVENT, ended)
  })

  it("keeps the server's own words, including a list of field problems", async () => {
    new FakeServer({
      "POST /platform/tenants": {
        status: 422,
        body: { detail: [{ loc: ["body", "owner_password"], msg: "Password is too weak", type: "value_error" }, { loc: ["body", "slug"], msg: "String should have at least 2 characters" }] },
      },
    }).install()
    await expect(platformApi.createTenant({ slug: "a", name: "A" })).rejects.toThrow(
      "owner_password: Password is too weak; slug: String should have at least 2 characters",
    )
  })

  it("says so when the server cannot be reached or its answer cannot be read, rather than showing nothing", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new TypeError("network"))))
    await expect(platformApi.listTenants()).rejects.toMatchObject({ status: 0 })
    vi.stubGlobal("fetch", vi.fn(async () => new Response("<html>", { status: 200 })))
    await expect(platformApi.listTenants()).rejects.toMatchObject({ status: 502 })
  })
})
