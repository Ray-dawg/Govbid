import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { api, ApiError, csrfToken, explain, SUSPENDED_EVENT, UNAUTHORIZED_EVENT } from "@/lib/api"
import { ago, bytes, closing, duration, fmtDate, money, severityTone, words } from "@/lib/format"
import { bidHref, hrefFor, parseHash } from "@/lib/router"

// ------------------------------------------------------------------------------------------ format

describe("money", () => {
  it("shows a dash, never a made-up number, when there is no value", () => {
    expect(money(null)).toBe("—")
    expect(money(undefined)).toBe("—")
    expect(money("")).toBe("—")
    expect(money("not a number")).toBe("—")
    expect(money(Number.NaN)).toBe("—")
  })
  it("formats CAD, with cents on request, and accepts the server's string amounts", () => {
    expect(money(1234567)).toContain("1,234,567")
    expect(money("11400.00", true)).toContain("11,400.00")
    expect(money(0)).toContain("0")
  })
})

describe("closing", () => {
  const now = Date.parse("2026-12-01T12:00:00Z")
  const at = (h: number) => new Date(now + h * 3_600_000).toISOString()
  it("uses the same bands as the server's reminders", () => {
    expect(closing(at(2), now).tone).toBe("urgent")
    expect(closing(at(24), now).tone).toBe("urgent")
    expect(closing(at(25), now).tone).toBe("soon")
    expect(closing(at(72), now).tone).toBe("soon")
    expect(closing(at(73), now).tone).toBe("ok")
  })
  it("says closed once it has passed, and says so plainly when there is no time", () => {
    expect(closing(at(-1), now)).toMatchObject({ text: "Closed", tone: "closed" })
    expect(closing(null, now).tone).toBe("none")
    expect(closing("garbage", now).tone).toBe("none")
  })
})

describe("duration / ago / words / bytes / dates", () => {
  it("reads at a glance", () => {
    expect(duration(3 * 3600 + 600)).toBe("3 h 10 min")
    expect(duration(2 * 86400 + 5 * 3600)).toBe("2 days 5 h")
    expect(duration(86400 + 3600)).toBe("1 day 1 h")
    expect(duration(-50)).toBe("0 min")
  })
  it("ago", () => {
    const now = Date.parse("2026-12-01T12:00:00Z")
    expect(ago("2026-12-01T11:59:50Z", now)).toBe("just now")
    expect(ago("2026-12-01T09:00:00Z", now)).toBe("3 h 0 min ago")
    expect(ago(null)).toBe("—")
  })
  it("words, bytes, dates, severity", () => {
    expect(words("draft_needs_input")).toBe("draft needs input")
    expect(bytes(null)).toBe("—")
    expect(bytes(500)).toBe("500 B")
    expect(bytes(67830)).toBe("66.2 KB")
    expect(fmtDate("2026-12-01T03:00:00Z")).toContain("2026")
    expect(fmtDate("nope")).toBe("—")
    expect(severityTone("urgent")).toBe("warn")
    expect(severityTone("info")).toBe("muted")
  })
})

// ------------------------------------------------------------------------------------------ router

describe("router", () => {
  it("parses and builds addresses that round-trip", () => {
    const r = parseHash("#/bids/abc-123/draft?x=1")
    expect(r.page).toBe("bid")
    expect(r.segments).toEqual(["abc-123", "draft"])
    expect(r.query.get("x")).toBe("1")
    expect(bidHref("abc-123", "draft")).toBe("#/bids/abc-123/draft")
    expect(parseHash(bidHref("abc-123")).segments).toEqual(["abc-123"])
  })
  it("falls back to the overview for anything unknown, and never throws", () => {
    expect(parseHash("").page).toBe("overview")
    expect(parseHash("#/nonsense/../x").page).toBe("overview")
    expect(parseHash("#/").page).toBe("overview")
  })
  it("encodes filters, drops empty ones", () => {
    expect(hrefFor("opportunities", [], { q: "a b&c", stage: undefined, label: "" })).toBe("#/opportunities?q=a%20b%26c")
    expect(parseHash("#/opportunities?q=a%20b%26c").query.get("q")).toBe("a b&c")
  })
})

// -------------------------------------------------------------------------------------------- api

function reply(status: number, body: unknown, headers: Record<string, string> = {}) {
  return Promise.resolve(
    new Response(body === undefined ? "" : typeof body === "string" ? body : JSON.stringify(body), { status, headers }),
  )
}

describe("api client", () => {
  const fetchMock = vi.fn()
  beforeEach(() => {
    fetchMock.mockReset()
    vi.stubGlobal("fetch", fetchMock)
  })
  afterEach(() => vi.unstubAllGlobals())

  it("keeps no token anywhere in script: nothing in sessionStorage or localStorage, and no Authorization header", async () => {
    document.cookie = "govbid_csrf=csrf-123; path=/"
    fetchMock.mockImplementation(() => reply(200, { ok: true }))
    await api.get("/bids", { limit: 5 })
    await api.post("/x", { a: 1 })
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe("/api/bids?limit=5")
    for (const [, i] of fetchMock.mock.calls) {
      expect(Object.keys(i.headers).map((k) => k.toLowerCase())).not.toContain("authorization")
      expect(i.credentials).toBe("same-origin") // the HttpOnly session cookie goes with the request
    }
    expect(window.sessionStorage.length).toBe(0)
    expect(window.localStorage.length).toBe(0)
    expect(init.headers).not.toHaveProperty("X-CSRF-Token") // a read carries no CSRF header
  })

  it("reads the CSRF value from the readable cookie, and only that cookie", () => {
    document.cookie = "other=1; path=/"
    document.cookie = "govbid_csrf_extra=nope; path=/"
    expect(csrfToken()).toBeNull()
    document.cookie = "govbid_csrf=abc%2Fdef; path=/"
    expect(csrfToken()).toBe("abc/def")
  })

  it.each([
    ["post", () => api.post("/bids/1/advance")],
    ["put", () => api.put("/controls", { dry_run: true })],
    ["patch", () => api.patch("/tenant/users/1", { role: "viewer" })],
    ["delete", () => api.delete("/tenant/support-grants/1")],
  ])("sends X-CSRF-Token on %s, taken from the cookie", async (_name, call) => {
    document.cookie = "govbid_csrf=tok-xyz; path=/"
    fetchMock.mockImplementation(() => reply(200, {}))
    await call()
    expect(fetchMock.mock.calls[0][1].headers["X-CSRF-Token"]).toBe("tok-xyz")
  })

  it("does not send X-CSRF-Token on a GET or on a download", async () => {
    document.cookie = "govbid_csrf=tok-xyz; path=/"
    fetchMock.mockImplementation(() => reply(200, {}))
    await api.get("/bids")
    expect(fetchMock.mock.calls[0][1].headers["X-CSRF-Token"]).toBeUndefined()
    fetchMock.mockImplementation(() => Promise.resolve(new Response("x", { status: 200 })))
    await api.blob("/documents/1/download")
    expect(fetchMock.mock.calls[1][1].headers["X-CSRF-Token"]).toBeUndefined()
    expect(fetchMock.mock.calls[1][1].credentials).toBe("same-origin")
  })

  it("a change with no CSRF cookie is still sent (the server says 'CSRF check failed', shown in its words)", async () => {
    fetchMock.mockImplementation(() => reply(403, { detail: "CSRF check failed" }))
    await expect(api.post("/x")).rejects.toThrow("CSRF check failed")
    expect(fetchMock.mock.calls[0][1].headers["X-CSRF-Token"]).toBeUndefined()
  })

  it.each([
    "A viewer can read but not change anything",
    "Owner role required",
    "Approver role required",
  ])("shows the server's own words for a role refusal: %s", async (detail) => {
    fetchMock.mockImplementation(() => reply(403, { detail }))
    await expect(api.post("/x")).rejects.toMatchObject({ status: 403, detail })
  })

  it("sends false as false: leaving a switch off is an answer, not silence", async () => {
    fetchMock.mockImplementation(() => reply(200, {}))
    await api.get("/opportunities", { open_only: false, needs_you: true, q: "", stage: undefined })
    expect(fetchMock.mock.calls[0][0]).toBe("/api/opportunities?open_only=false&needs_you=true")
  })

  it("posts JSON, and a FormData upload is passed through untouched", async () => {
    fetchMock.mockImplementation(() => reply(200, {}))
    await api.post("/x", { a: 1 })
    expect(fetchMock.mock.calls[0][1].headers["Content-Type"]).toBe("application/json")
    const form = new FormData()
    form.append("file", new Blob(["x"]), "a.pdf")
    await api.post("/upload", form)
    expect(fetchMock.mock.calls[1][1].body).toBe(form)
    expect(fetchMock.mock.calls[1][1].headers["Content-Type"]).toBeUndefined()
  })

  it("a 401 ends the session everywhere, except a failed sign-in or the who-am-I check", async () => {
    const heard = vi.fn()
    window.addEventListener(UNAUTHORIZED_EVENT, heard)
    fetchMock.mockImplementation(() => reply(401, { detail: "Authentication required" }))
    await expect(api.get("/bids")).rejects.toMatchObject({ status: 401 })
    expect(heard).toHaveBeenCalledTimes(1)

    await expect(api.post("/auth/login", { email: "a", password: "b" })).rejects.toBeInstanceOf(ApiError)
    await expect(api.get("/auth/me")).rejects.toMatchObject({ status: 401 })
    expect(heard).toHaveBeenCalledTimes(1) // a wrong password or "nobody is signed in" is an answer, not a lost session
    window.removeEventListener(UNAUTHORIZED_EVENT, heard)
  })

  it("a suspended business is announced once, in the server's words", async () => {
    const heard = vi.fn()
    window.addEventListener(SUSPENDED_EVENT, heard)
    const detail = "This business is suspended. Contact the platform operator."
    fetchMock.mockImplementation(() => reply(403, { detail }))
    await expect(api.get("/bids")).rejects.toMatchObject({ status: 403, detail })
    expect(heard).toHaveBeenCalledTimes(1)
    expect((heard.mock.calls[0][0] as CustomEvent).detail).toBe(detail)
    // any other 403 is not a suspension
    fetchMock.mockImplementation(() => reply(403, { detail: "Owner role required" }))
    await expect(api.get("/bids")).rejects.toThrow("Owner role required")
    expect(heard).toHaveBeenCalledTimes(1)
    window.removeEventListener(SUSPENDED_EVENT, heard)
  })

  it("shows the server's own words for a refusal", async () => {
    fetchMock.mockImplementation(() => reply(409, { detail: "This bid has an open escalation; a human must resolve it first." }))
    await expect(api.post("/bids/1/advance")).rejects.toThrow("This bid has an open escalation; a human must resolve it first.")
  })

  it("turns FastAPI's list of field problems into one readable sentence", () => {
    const body = { detail: [{ loc: ["body", "reason"], msg: "String should have at least 3 characters" }, { loc: ["body", "label"], msg: "Input should be 'DIRECT'" }] }
    expect(explain(body, "x")).toBe("reason: String should have at least 3 characters; label: Input should be 'DIRECT'")
    expect(explain(null, "fallback")).toBe("fallback")
    expect(explain({ detail: 5 }, "fallback")).toBe("fallback")
  })

  it("a server error and an unreachable server are never presented as success or as empty", async () => {
    fetchMock.mockImplementation(() => reply(500, "<html>boom</html>"))
    await expect(api.get("/bids")).rejects.toThrow(/server hit an error/i)
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"))
    await expect(api.get("/bids")).rejects.toMatchObject({ status: 0, detail: expect.stringContaining("Cannot reach") })
    fetchMock.mockImplementation(() => reply(429, { detail: "Too many requests" }))
    await expect(api.get("/bids")).rejects.toThrow("Too many requests")
  })
})
