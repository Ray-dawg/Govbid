import { useState } from "react"
import { act, render, renderHook, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { Gate } from "@/components/gate"
import { LoginScreen } from "@/components/login"
import { api, ApiError } from "@/lib/api"
import { SessionProvider, useRole, useSession } from "@/lib/session"
import { useAction, useQuery } from "@/lib/use-api"

function deferred<T>() {
  let resolve!: (v: T) => void
  let reject!: (e: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

describe("useQuery", () => {
  it("drops an answer that arrives after a newer question (no stale data on screen)", async () => {
    const first = deferred<string>()
    const second = deferred<string>()
    const calls = [first, second]
    let i = 0
    const { result, rerender } = renderHook(({ k }) => useQuery(() => calls[i++].promise, [k]), { initialProps: { k: 1 } })
    rerender({ k: 2 }) // a new question while the first is still in flight
    await act(async () => {
      second.resolve("new")
    })
    await act(async () => {
      first.resolve("old") // the slow, superseded answer lands last
    })
    await waitFor(() => expect(result.current.data).toBe("new"))
  })

  it("a failed refresh keeps the last good data on screen AND reports the error", async () => {
    let n = 0
    const { result } = renderHook(() =>
      useQuery(async () => {
        n++
        if (n > 1) throw new ApiError(503, "The server is halted")
        return "good"
      }, []),
    )
    await waitFor(() => expect(result.current.data).toBe("good"))
    await act(async () => {
      await result.current.reload()
    })
    expect(result.current.data).toBe("good") // not blanked
    expect(result.current.error?.message).toBe("The server is halted") // and not hidden
  })

  it("a failure on first load is an error, not an empty result", async () => {
    const { result } = renderHook(() =>
      useQuery(async () => {
        throw new ApiError(500, "boom")
      }, []),
    )
    await waitFor(() => expect(result.current.error).not.toBeNull())
    expect(result.current.data).toBeNull()
    expect(result.current.loading).toBe(false)
  })
})

describe("useAction", () => {
  it("is busy while it runs, and keeps the server's explanation if it fails", async () => {
    const d = deferred<string>()
    const { result } = renderHook(() => useAction(() => d.promise))
    let done: Promise<unknown>
    act(() => {
      done = result.current.run()
    })
    expect(result.current.busy).toBe(true)
    await act(async () => {
      d.reject(new ApiError(409, "already decided"))
      await done
    })
    expect(result.current.busy).toBe(false)
    expect(result.current.error?.message).toBe("already decided")
  })
})

describe("LoginScreen", () => {
  const fetchMock = vi.fn()
  beforeEach(() => {
    fetchMock.mockReset()
    vi.stubGlobal("fetch", fetchMock)
  })
  afterEach(() => vi.unstubAllGlobals())

  function show() {
    return render(
      <SessionProvider>
        <LoginScreen />
      </SessionProvider>,
    )
  }
  const respond = (status: number, body: unknown) =>
    fetchMock.mockImplementation(() => Promise.resolve(new Response(JSON.stringify(body), { status })))

  it("keeps the password hidden and the button off until both fields are filled", async () => {
    show()
    expect(screen.getByLabelText("Password")).toHaveAttribute("type", "password")
    const button = screen.getByRole("button", { name: "Sign in" })
    expect(button).toBeDisabled()
    await userEvent.type(screen.getByLabelText("Email"), "a@b.test")
    expect(button).toBeDisabled()
    await userEvent.type(screen.getByLabelText("Password"), "x")
    expect(button).toBeEnabled()
  })

  it("explains a wrong password without saying which half was wrong", async () => {
    respond(401, { detail: "Invalid email or password" })
    show()
    await userEvent.type(screen.getByLabelText("Email"), "a@b.test")
    await userEvent.type(screen.getByLabelText("Password"), "wrong")
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }))
    const alert = await screen.findByRole("alert")
    expect(alert).toHaveTextContent(/do not match/i)
    expect(alert).toHaveTextContent(/locked/i)
    expect(sessionStorage.length).toBe(0)
  })

  it("tells the person to wait when they are being rate limited", async () => {
    respond(429, { detail: "Too many requests" })
    show()
    await userEvent.type(screen.getByLabelText("Email"), "a@b.test")
    await userEvent.type(screen.getByLabelText("Password"), "x")
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }))
    expect(await screen.findByRole("alert")).toHaveTextContent(/wait a minute/i)
  })

  it("signs in with the cookie session: no token is kept in script, sessionStorage or localStorage", async () => {
    respond(200, {
      token_type: "cookie",
      expires_at: "x",
      csrf_token: "csrf-abc",
      user: { id: "1", email: "a@b.test", role: "owner" },
      tenant: { id: "t", slug: "acme", name: "Acme Ltd", status: "active" },
    })
    show()
    await userEvent.type(screen.getByLabelText("Email"), "a@b.test")
    await userEvent.type(screen.getByLabelText("Password"), "x")
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => u === "/api/auth/login")).toBe(true))
    await waitFor(() => expect(screen.getByRole("button", { name: "Sign in" })).toBeEnabled())
    expect(sessionStorage.length).toBe(0)
    expect(localStorage.length).toBe(0)
    expect(JSON.stringify({ ...sessionStorage, ...localStorage })).not.toContain("csrf-abc")
  })
})

// ------------------------------------------------------------------------------------------ the session

function Probe() {
  const s = useSession()
  const r = useRole()
  return (
    <div>
      <p data-testid="status">{s.status}</p>
      <p data-testid="who">{s.user ? `${s.user.email}/${s.user.role}` : "nobody"}</p>
      <p data-testid="business">{s.tenant?.name ?? "no business"}</p>
      <p data-testid="notice">{s.notice ?? ""}</p>
      <p data-testid="canWork">{String(r.canWork)}</p>
      <p data-testid="isOwner">{String(r.isOwner)}</p>
      <button onClick={() => void s.signOut()}>out</button>
    </div>
  )
}

describe("SessionProvider", () => {
  const fetchMock = vi.fn()
  beforeEach(() => {
    fetchMock.mockReset()
    vi.stubGlobal("fetch", fetchMock)
  })
  afterEach(() => vi.unstubAllGlobals())
  const me = (role: string) => ({ id: "1", email: "p@b.test", role, tenant: { id: "t", slug: "acme", name: "Acme Ltd", status: "active" } })
  const reply = (status: number, body: unknown) => Promise.resolve(new Response(JSON.stringify(body), { status }))

  it("asks the server who is signed in on load (the cookie is invisible to script) and learns the business and role", async () => {
    fetchMock.mockImplementation(() => reply(200, me("approver")))
    render(
      <SessionProvider>
        <Probe />
      </SessionProvider>,
    )
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("signed_in"))
    expect(fetchMock.mock.calls[0][0]).toBe("/api/auth/me")
    expect(fetchMock.mock.calls[0][1].headers.Authorization).toBeUndefined()
    expect(screen.getByTestId("who")).toHaveTextContent("p@b.test/approver")
    expect(screen.getByTestId("business")).toHaveTextContent("Acme Ltd")
    expect(screen.getByTestId("canWork")).toHaveTextContent("true")
    expect(screen.getByTestId("isOwner")).toHaveTextContent("false")
    expect(sessionStorage.length).toBe(0)
    expect(localStorage.length).toBe(0)
  })

  it("a 401 from /auth/me just means nobody is signed in: the sign-in screen, no scary notice", async () => {
    fetchMock.mockImplementation(() => reply(401, { detail: "Authentication required" }))
    render(
      <SessionProvider>
        <Probe />
      </SessionProvider>,
    )
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("signed_out"))
    expect(screen.getByTestId("notice")).toHaveTextContent("")
  })

  it("a server that cannot be reached is said, not hidden behind the sign-in screen", async () => {
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"))
    render(
      <SessionProvider>
        <Probe />
      </SessionProvider>,
    )
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("signed_out"))
    expect(screen.getByTestId("notice")).toHaveTextContent(/Cannot reach the GovBid server/)
  })

  it("sign out clears the in-memory session, and sends the CSRF header so the server can clear the cookie", async () => {
    document.cookie = "govbid_csrf=tok-out; path=/"
    fetchMock.mockImplementation((url: string) => (url === "/api/auth/me" ? reply(200, me("owner")) : reply(200, { ok: true })))
    render(
      <SessionProvider>
        <Probe />
      </SessionProvider>,
    )
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("signed_in"))
    await userEvent.click(screen.getByRole("button", { name: "out" }))
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("signed_out"))
    expect(screen.getByTestId("who")).toHaveTextContent("nobody")
    expect(screen.getByTestId("business")).toHaveTextContent("no business")
    const logout = fetchMock.mock.calls.find(([u]) => u === "/api/auth/logout")!
    expect(logout[1].method).toBe("POST")
    expect(logout[1].headers["X-CSRF-Token"]).toBe("tok-out")
  })

  it("if the server does not confirm sign-out, the person is told (the cookie is only the server's to clear)", async () => {
    fetchMock.mockImplementation((url: string) =>
      url === "/api/auth/me" ? reply(200, me("owner")) : reply(500, { detail: "database unavailable" }),
    )
    render(
      <SessionProvider>
        <Probe />
      </SessionProvider>,
    )
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("signed_in"))
    await userEvent.click(screen.getByRole("button", { name: "out" }))
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("signed_out"))
    expect(screen.getByTestId("notice")).toHaveTextContent(/did not confirm/)
    expect(screen.getByTestId("notice")).toHaveTextContent(/database unavailable/)
  })

  it("a 401 from any later request ends the session everywhere", async () => {
    fetchMock.mockImplementation((url: string) => (url === "/api/auth/me" ? reply(200, me("owner")) : reply(401, { detail: "Authentication required" })))
    render(
      <SessionProvider>
        <Probe />
      </SessionProvider>,
    )
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("signed_in"))
    await act(async () => {
      await api.get("/bids").catch(() => {})
    })
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("signed_out"))
    expect(screen.getByTestId("notice")).toHaveTextContent("Your session has ended")
  })
})

describe("Gate: a suspended business", () => {
  const fetchMock = vi.fn()
  beforeEach(() => {
    fetchMock.mockReset()
    vi.stubGlobal("fetch", fetchMock)
  })
  afterEach(() => vi.unstubAllGlobals())
  const SUSPENDED = "This business is suspended. Contact the platform operator."
  const reply = (status: number, body: unknown) => Promise.resolve(new Response(JSON.stringify(body), { status }))
  const meBody = { id: "1", email: "p@b.test", role: "owner", tenant: { id: "t", slug: "acme", name: "Acme Ltd", status: "active" } }

  function Inside() {
    const [msg, setMsg] = useState("")
    return (
      <div>
        <p>the app</p>
        <button onClick={() => void api.post("/bids/1/advance").catch((e) => setMsg(e.message))}>do something</button>
        <p>{msg}</p>
      </div>
    )
  }

  it("a 403 'suspended' from any request replaces the whole app with a clear screen and a sign-out button", async () => {
    fetchMock.mockImplementation((url: string) => (url === "/api/auth/me" ? reply(200, meBody) : url === "/api/auth/logout" ? reply(200, {}) : reply(403, { detail: SUSPENDED })))
    render(
      <SessionProvider>
        <Gate>
          <Inside />
        </Gate>
      </SessionProvider>,
    )
    await userEvent.click(await screen.findByRole("button", { name: "do something" }))
    const alert = await screen.findByRole("alert")
    expect(alert).toHaveTextContent(SUSPENDED)
    expect(alert).toHaveTextContent("Acme Ltd is suspended")
    expect(screen.queryByText("the app")).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }))
    await waitFor(() => expect(screen.getByRole("button", { name: "Sign in" })).toBeInTheDocument())
  })

  it("a suspended business found at load shows the same screen", async () => {
    fetchMock.mockImplementation(() => reply(403, { detail: SUSPENDED }))
    render(
      <SessionProvider>
        <Gate>
          <Inside />
        </Gate>
      </SessionProvider>,
    )
    expect(await screen.findByRole("alert")).toHaveTextContent(SUSPENDED)
    expect(screen.getByRole("button", { name: "Sign out" })).toBeInTheDocument()
  })
})
