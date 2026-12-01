import { render, screen } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { safeHref } from "@/components/bid/shared-bid"
import { api, getToken, setToken, UNAUTHORIZED_EVENT } from "@/lib/api"
import { parseHash, useUnsavedGuard } from "@/lib/router"

// Defects found by an independent review of the shared library, each pinned so it cannot come back.

const reply = (status: number, body: unknown) =>
  Promise.resolve(new Response(body === undefined ? "" : typeof body === "string" ? body : JSON.stringify(body), { status }))

describe("api client: an answer that cannot be read is an error", () => {
  const fetchMock = vi.fn()
  beforeEach(() => {
    fetchMock.mockReset()
    vi.stubGlobal("fetch", fetchMock)
  })
  afterEach(() => vi.unstubAllGlobals())

  it("a 200 with a body that is not JSON is not shown as data", async () => {
    fetchMock.mockImplementation(() => reply(200, "<html>proxy error page</html>"))
    await expect(api.get("/controls")).rejects.toMatchObject({ status: 502 })
  })

  it("a GET that answers 200 with nothing is an error, not 'no data'", async () => {
    fetchMock.mockImplementation(() => reply(200, undefined))
    await expect(api.get("/controls")).rejects.toThrow(/could not be read/)
  })

  it("a POST that answers with an empty body is still a success", async () => {
    fetchMock.mockImplementation(() => reply(200, undefined))
    await expect(api.post("/x", {})).resolves.toBeNull()
  })

  it("a download refused with 401 ends the session like any other request", async () => {
    setToken("tok")
    const heard = vi.fn()
    window.addEventListener(UNAUTHORIZED_EVENT, heard)
    fetchMock.mockImplementation(() => reply(401, { detail: "expired" }))
    await expect(api.blob("/documents/1/download")).rejects.toMatchObject({ status: 401 })
    expect(getToken()).toBeNull()
    expect(heard).toHaveBeenCalled()
    window.removeEventListener(UNAUTHORIZED_EVENT, heard)
  })
})

describe("router: a malformed address never breaks the app", () => {
  it("survives a bad escape and keeps what was typed", () => {
    expect(() => parseHash("#/bids/%E0%A4%A/draft")).not.toThrow()
    expect(parseHash("#/bids/%E0%A4%A/draft").segments[1]).toBe("draft")
  })
})

describe("safeHref: tender data is never a script", () => {
  it.each(["javascript:alert(1)", "JaVaScRiPt:alert(document.cookie)", "data:text/html,x", "vbscript:msgbox(1)", "file:///etc/passwd", "not a url", "", null, undefined])(
    "refuses %s",
    (u) => {
      expect(safeHref(u as string | null | undefined)).toBeNull()
    },
  )
  it("allows plain web addresses", () => {
    expect(safeHref("https://canadabuys.canada.ca/en/x")).toBe("https://canadabuys.canada.ca/en/x")
    expect(safeHref("http://example.test/a")).toBe("http://example.test/a")
  })
})

function Editor({ dirty }: { dirty: boolean }) {
  useUnsavedGuard(dirty, "unsaved!")
  return <p>editor</p>
}

const settle = () => new Promise((r) => setTimeout(r, 20))

describe("useUnsavedGuard", () => {
  afterEach(() => {
    vi.restoreAllMocks()
    window.location.hash = ""
  })

  it("asks before an in-app address change with unsaved edits, and puts the address back on 'stay'", async () => {
    window.location.hash = "#/bids/1/draft"
    const ask = vi.spyOn(window, "confirm").mockReturnValue(false)
    render(<Editor dirty />)
    window.location.hash = "#/queue"
    await settle()
    expect(ask).toHaveBeenCalledWith("unsaved!")
    expect(window.location.hash).toBe("#/bids/1/draft")
  })

  it("lets the person leave when they say so", async () => {
    window.location.hash = "#/bids/1/draft"
    vi.spyOn(window, "confirm").mockReturnValue(true)
    render(<Editor dirty />)
    window.location.hash = "#/queue"
    await settle()
    expect(window.location.hash).toBe("#/queue")
  })

  it("does not ask when nothing is unsaved", async () => {
    const ask = vi.spyOn(window, "confirm").mockReturnValue(false)
    render(<Editor dirty={false} />)
    window.location.hash = "#/queue"
    await settle()
    expect(ask).not.toHaveBeenCalled()
    expect(screen.getByText("editor")).toBeInTheDocument()
  })

  it("also warns when the tab is closed", () => {
    render(<Editor dirty />)
    const ev = new Event("beforeunload", { cancelable: true })
    window.dispatchEvent(ev)
    expect(ev.defaultPrevented).toBe(true)
  })
})
