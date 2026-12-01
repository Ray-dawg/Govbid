import { act, render, renderHook, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { LoginScreen } from "@/components/login"
import { ApiError } from "@/lib/api"
import { SessionProvider } from "@/lib/session"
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
    expect(sessionStorage.getItem("govbid.session")).toBeNull()
  })

  it("tells the person to wait when they are being rate limited", async () => {
    respond(429, { detail: "Too many requests" })
    show()
    await userEvent.type(screen.getByLabelText("Email"), "a@b.test")
    await userEvent.type(screen.getByLabelText("Password"), "x")
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }))
    expect(await screen.findByRole("alert")).toHaveTextContent(/wait a minute/i)
  })

  it("keeps the token for this tab only (sessionStorage) on success", async () => {
    respond(200, { access_token: "tok", token_type: "bearer", expires_at: "x", user: { id: "1", email: "a@b.test", role: "admin" } })
    show()
    await userEvent.type(screen.getByLabelText("Email"), "a@b.test")
    await userEvent.type(screen.getByLabelText("Password"), "x")
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }))
    await waitFor(() => expect(sessionStorage.getItem("govbid.session")).toBe("tok"))
    expect(localStorage.getItem("govbid.session")).toBeNull()
  })
})
