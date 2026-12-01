import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { api, ApiError, explain, getToken, setToken, UNAUTHORIZED_EVENT } from "@/lib/api"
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

  it("keeps the session token in sessionStorage and never in localStorage", () => {
    setToken("tok")
    expect(window.sessionStorage.getItem("govbid.session")).toBe("tok")
    expect(JSON.stringify({ ...window.localStorage })).not.toContain("tok")
    expect(getToken()).toBe("tok")
    setToken(null)
    expect(getToken()).toBeNull()
  })

  it("sends the token as a bearer header, never in the URL", async () => {
    setToken("secret-token")
    fetchMock.mockImplementation(() => reply(200, { ok: true }))
    await api.get("/bids", { limit: 5 })
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe("/api/bids?limit=5")
    expect(String(url)).not.toContain("secret-token")
    expect(init.headers.Authorization).toBe("Bearer secret-token")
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

  it("a 401 ends the session everywhere, except a failed sign-in", async () => {
    setToken("tok")
    const heard = vi.fn()
    window.addEventListener(UNAUTHORIZED_EVENT, heard)
    fetchMock.mockImplementation(() => reply(401, { detail: "Invalid or expired session" }))
    await expect(api.get("/bids")).rejects.toMatchObject({ status: 401 })
    expect(getToken()).toBeNull()
    expect(heard).toHaveBeenCalledTimes(1)

    setToken("tok2")
    await expect(api.post("/auth/login", { email: "a", password: "b" })).rejects.toBeInstanceOf(ApiError)
    expect(getToken()).toBe("tok2") // a wrong password must not sign out a session that exists
    expect(heard).toHaveBeenCalledTimes(1)
    window.removeEventListener(UNAUTHORIZED_EVENT, heard)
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
