import { render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { LoginScreen } from "@/components/login"
import { SecondFactorStep, groupKey, type ChallengeApi } from "@/components/second-factor"
import { SecurityPanel, type SecurityApi } from "@/components/security-panel"
import { TeamTab } from "@/components/settings/team-tab"
import { ApiError } from "@/lib/api"
import { SessionProvider } from "@/lib/session"
import type { TeamUser } from "@/lib/tenant-types"
import type { Enrolment, LoginResponse, Role, SecondFactorState } from "@/lib/types"
import { fakeFetch, sessionWrapper, setCsrfCookie } from "./helpers"
import { FakeServer, STAFF, setCsrfCookie as setPlatformCsrf, showPlatform } from "./platform-fake"

// The second step of signing in, setting up and replacing a factor, and the owner's reset. The HTTP boundary is faked;
// what each screen sends, and what it shows when the server refuses, is checked.

const SESSION: LoginResponse = {
  token_type: "cookie",
  expires_at: "2099-01-01T00:00:00Z",
  csrf_token: "c",
  user: { id: "u1", email: "owner@acme.test", role: "owner" },
  tenant: { id: "t", slug: "acme", name: "Acme Ltd", status: "active" },
}
const ENROLMENT: Enrolment = { secret: "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567", uri: "otpauth://totp/GovBid:owner%40acme.test?secret=ABCDEFGH", issuer: "GovBid", account: "owner@acme.test" }
const CODES = Array.from({ length: 10 }, (_, i) => `code${i}-aaaa-bbbb-cccc`)

function api(over: Partial<ChallengeApi<LoginResponse>> = {}): ChallengeApi<LoginResponse> & { calls: string[] } {
  const calls: string[] = []
  return {
    calls,
    verify: async (ch, code) => {
      calls.push(`verify:${ch}:${code}`)
      return SESSION
    },
    begin: async (ch) => {
      calls.push(`begin:${ch}`)
      return ENROLMENT
    },
    confirm: async (ch, code) => {
      calls.push(`confirm:${ch}:${code}`)
      return { ...SESSION, recovery_codes: CODES }
    },
    ...over,
  }
}

describe("the second step of a sign-in", () => {
  it("asks for a code, sends it with the challenge, and lets the person in", async () => {
    const a = api()
    const done = vi.fn()
    render(<SecondFactorStep kind="verify" challenge="chal-1" api={a} onSignedIn={done} onStartOver={() => {}} />)
    const button = screen.getByRole("button", { name: "Sign in" })
    expect(button).toBeDisabled()
    await userEvent.type(screen.getByLabelText("Code"), "123 456")
    await userEvent.click(button)
    await waitFor(() => expect(done).toHaveBeenCalledWith(SESSION))
    expect(a.calls).toEqual(["verify:chal-1:123 456"])
  })

  it("says in the server's words that a code did not work, empties the box and lets them try again", async () => {
    let n = 0
    const a = api({
      verify: async () => {
        if (n++ === 0) throw new ApiError(401, "That code did not work")
        return SESSION
      },
    })
    const done = vi.fn()
    render(<SecondFactorStep kind="verify" challenge="c" api={a} onSignedIn={done} onStartOver={() => {}} />)
    await userEvent.type(screen.getByLabelText("Code"), "000000")
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("That code did not work")
    expect(screen.getByLabelText("Code")).toHaveValue("")
    expect(done).not.toHaveBeenCalled()
    await userEvent.type(screen.getByLabelText("Code"), "654321")
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }))
    await waitFor(() => expect(done).toHaveBeenCalled())
  })

  it("tells the person to wait when they are rate limited", async () => {
    const a = api({
      verify: async () => {
        throw new ApiError(429, "Too many requests")
      },
    })
    render(<SecondFactorStep kind="verify" challenge="c" api={a} onSignedIn={() => {}} onStartOver={() => {}} />)
    await userEvent.type(screen.getByLabelText("Code"), "111111")
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }))
    expect(await screen.findByRole("alert")).toHaveTextContent(/wait a minute/i)
  })

  it("tells them a recovery code works here, and offers a way to start over", async () => {
    const over = vi.fn()
    render(<SecondFactorStep kind="verify" challenge="c" api={api()} onSignedIn={() => {}} onStartOver={over} />)
    expect(screen.getByText(/recovery codes here instead/i)).toBeInTheDocument()
    await userEvent.click(screen.getByRole("button", { name: "Start over" }))
    expect(over).toHaveBeenCalled()
  })

  it("sets up a required factor: setup key first, then a code, then the recovery codes, and only then is the person in", async () => {
    const a = api()
    const done = vi.fn()
    render(<SecondFactorStep kind="enrol" challenge="enrol-1" api={a} onSignedIn={done} onStartOver={() => {}} />)
    expect(screen.getByText(/Your role needs a second step/)).toBeInTheDocument()
    expect(a.calls).toEqual([]) // nothing is generated until the person asks

    await userEvent.click(screen.getByRole("button", { name: "Show my setup key" }))
    expect(await screen.findByLabelText("Setup key")).toHaveTextContent(groupKey(ENROLMENT.secret))
    expect(screen.getByRole("link", { name: /open it in your authenticator app/i })).toHaveAttribute("href", ENROLMENT.uri)
    expect(a.calls).toEqual(["begin:enrol-1"])

    await userEvent.type(screen.getByLabelText("6-digit code"), "123456")
    await userEvent.click(screen.getByRole("button", { name: "Confirm and continue" }))
    // the codes are shown BEFORE the person is let in, and the key is gone from the screen
    const list = await screen.findByRole("list", { name: "Recovery codes" })
    expect(within(list).getAllByRole("listitem")).toHaveLength(10)
    expect(screen.queryByLabelText("Setup key")).not.toBeInTheDocument()
    expect(done).not.toHaveBeenCalled()
    const go = screen.getByRole("button", { name: "Continue" })
    expect(go).toBeDisabled()
    await userEvent.click(screen.getByLabelText(/I have saved these codes/))
    expect(go).toBeEnabled()
    await userEvent.click(go)
    expect(done).toHaveBeenCalledWith({ ...SESSION, recovery_codes: CODES })
    expect(a.calls).toEqual(["begin:enrol-1", "confirm:enrol-1:123456"])
  })

  it("a wrong first code is refused in words and nothing is turned on", async () => {
    const a = api({
      confirm: async () => {
        throw new ApiError(422, "That code did not match; try the next one")
      },
    })
    const done = vi.fn()
    render(<SecondFactorStep kind="enrol" challenge="c" api={a} onSignedIn={done} onStartOver={() => {}} />)
    await userEvent.click(screen.getByRole("button", { name: "Show my setup key" }))
    await userEvent.type(await screen.findByLabelText("6-digit code"), "000000")
    await userEvent.click(screen.getByRole("button", { name: "Confirm and continue" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("That code did not match")
    expect(screen.queryByRole("list", { name: "Recovery codes" })).not.toBeInTheDocument()
    expect(done).not.toHaveBeenCalled()
  })

  it("an expired sign-in is said so, in the server's words", async () => {
    const a = api({
      begin: async () => {
        throw new ApiError(401, "That sign-in has expired; start again")
      },
    })
    render(<SecondFactorStep kind="enrol" challenge="old" api={a} onSignedIn={() => {}} onStartOver={() => {}} />)
    await userEvent.click(screen.getByRole("button", { name: "Show my setup key" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("expired")
  })

  it("groups the key in fours, as authenticator apps show it", () => {
    expect(groupKey("ABCDEFGHIJKL")).toBe("ABCD EFGH IJKL")
  })
})

describe("the business sign-in", () => {
  const fx = { current: null as ReturnType<typeof fakeFetch> | null }
  function install(routes: Parameters<typeof fakeFetch>[0]) {
    fx.current = fakeFetch(routes)
    vi.stubGlobal("fetch", vi.fn(fx.current.impl))
  }
  beforeEach(() => setCsrfCookie("csrf-1"))
  afterEach(() => vi.unstubAllGlobals())

  const show = () =>
    render(
      <SessionProvider>
        <LoginScreen />
      </SessionProvider>,
    )

  async function password() {
    await userEvent.type(await screen.findByLabelText("Email"), "owner@acme.test")
    await userEvent.type(screen.getByLabelText("Password"), "a long enough password")
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }))
  }

  it("a correct password for someone with a factor shows the second step, not the app", async () => {
    install({
      "GET /api/auth/me": [401, { detail: "Authentication required" }],
      "POST /api/auth/login": [200, { mfa: { kind: "verify", challenge: "chal", expires_in: 300 } }],
    })
    show()
    await password()
    expect(await screen.findByRole("heading", { name: "One more step" })).toBeInTheDocument()
    expect(screen.queryByLabelText("Password")).not.toBeInTheDocument()
    expect(sessionStorage.length + localStorage.length).toBe(0)
  })

  it("finishes with the code: the challenge goes with it, and signing in is only then done", async () => {
    install({
      "GET /api/auth/me": [401, { detail: "Authentication required" }],
      "POST /api/auth/login": [200, { mfa: { kind: "verify", challenge: "chal", expires_in: 300 } }],
      "POST /api/auth/mfa/verify": [200, SESSION],
    })
    show()
    await password()
    await userEvent.type(await screen.findByLabelText("Code"), "123456")
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }))
    await waitFor(() => expect(fx.current!.calls.some((c) => c.url === "/api/auth/mfa/verify")).toBe(true))
    expect(fx.current!.calls.find((c) => c.url === "/api/auth/mfa/verify")!.body).toEqual({ challenge: "chal", code: "123456" })
    expect(fx.current!.calls.find((c) => c.url === "/api/auth/mfa/verify")!.headers["X-CSRF-Token"]).toBe("csrf-1")
  })

  it("start over goes back to the password and forgets it", async () => {
    install({
      "GET /api/auth/me": [401, { detail: "Authentication required" }],
      "POST /api/auth/login": [200, { mfa: { kind: "enrol", challenge: "chal", expires_in: 300 } }],
    })
    show()
    await password()
    expect(await screen.findByText("Set up your second factor")).toBeInTheDocument()
    await userEvent.click(screen.getByRole("button", { name: "Start over" }))
    expect(await screen.findByLabelText("Password")).toHaveValue("")
  })

  it("a wrong code does not end the sign-in as 'your session ended' and does not leave the step", async () => {
    install({
      "GET /api/auth/me": [401, { detail: "Authentication required" }],
      "POST /api/auth/login": [200, { mfa: { kind: "verify", challenge: "chal", expires_in: 300 } }],
      "POST /api/auth/mfa/verify": [401, { detail: "That code did not work" }],
    })
    show()
    await password()
    await userEvent.type(await screen.findByLabelText("Code"), "000000")
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("That code did not work")
    expect(screen.queryByText(/Your session has ended/)).not.toBeInTheDocument()
    expect(screen.getByLabelText("Code")).toBeInTheDocument()
  })
})

describe("the platform sign-in", () => {
  beforeEach(() => setPlatformCsrf("csrf-abc"))
  afterEach(() => {
    setPlatformCsrf(null)
    window.location.hash = ""
    vi.unstubAllGlobals()
  })

  it("asks every member of the staff for the second step before the screens appear", async () => {
    const server = new FakeServer({
      "GET /platform/auth/me": { status: 401, body: { detail: "Not authenticated" } },
      "POST /platform/auth/login": { status: 200, body: { mfa: { kind: "verify", challenge: "staff-chal", expires_in: 300 } } },
      "POST /platform/auth/mfa/verify": {
        status: 200,
        body: { expires_at: "2099-01-01T00:00:00Z", staff: STAFF, second_factor: { method: "totp", recovery_codes_left: 10 } },
      },
      "GET /platform/tenants": { status: 200, body: { tenants: [] } },
    }).install()
    showPlatform()
    await userEvent.type(await screen.findByLabelText("Email"), "ops@platform.test")
    await userEvent.type(screen.getByLabelText("Password"), "correct horse")
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }))
    expect(await screen.findByRole("heading", { name: "One more step" })).toBeInTheDocument()
    expect(screen.queryByRole("navigation", { name: "Platform administration" })).not.toBeInTheDocument()
    await userEvent.type(screen.getByLabelText("Code"), "123456")
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }))
    expect(await screen.findByText(/Signed in as/)).toHaveTextContent("ops@platform.test")
    expect(server.to("POST", "/platform/auth/mfa/verify")[0].body).toEqual({ challenge: "staff-chal", code: "123456" })
  })

  it("a wrong staff code stays on the step and is not reported as a session that ended", async () => {
    new FakeServer({
      "GET /platform/auth/me": { status: 401, body: { detail: "Not authenticated" } },
      "POST /platform/auth/login": { status: 200, body: { mfa: { kind: "verify", challenge: "c", expires_in: 300 } } },
      "POST /platform/auth/mfa/verify": { status: 401, body: { detail: "That code did not work" } },
    }).install()
    showPlatform()
    await userEvent.type(await screen.findByLabelText("Email"), "ops@platform.test")
    await userEvent.type(screen.getByLabelText("Password"), "correct horse")
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }))
    await userEvent.type(await screen.findByLabelText("Code"), "000000")
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("That code did not work")
    expect(screen.queryByText(/platform session has ended/)).not.toBeInTheDocument()
  })
})

describe("the Security screen", () => {
  function secApi(state: SecondFactorState | undefined, over: Partial<SecurityApi> = {}) {
    const calls: string[] = []
    const a: SecurityApi = {
      status: async () => state,
      begin: async (code) => {
        calls.push(code ? `begin:${code}` : "begin")
        return ENROLMENT
      },
      confirm: async (code) => {
        calls.push(`confirm:${code}`)
        return { recovery_codes: CODES }
      },
      newCodes: async (code) => {
        calls.push(`new:${code}`)
        return { recovery_codes: CODES.map((c) => `n-${c}`) }
      },
      ...over,
    }
    return { a, calls }
  }

  it("says whether it is set up, whether it is required, and warns when the recovery codes run low", async () => {
    const { a } = secApi({ enrolled: true, required: true, recovery_codes_left: 2 })
    render(<SecurityPanel api={a} who="you" />)
    expect(await screen.findByText("Set up")).toBeInTheDocument()
    expect(screen.getByText("Required")).toBeInTheDocument()
    expect(screen.getByText(/only 2 recovery codes left/)).toBeInTheDocument()
    expect(screen.getByText(/Platform support access cannot do it/)).toBeInTheDocument()
  })

  it("replaces the authenticator: a code from the current one first, then the new key, a code, and the new recovery codes", async () => {
    const { a, calls } = secApi({ enrolled: true, required: true, recovery_codes_left: 9 })
    render(<SecurityPanel api={a} who="you" />)
    await userEvent.click(await screen.findByRole("button", { name: "Replace my authenticator" }))
    // nothing is started until the person shows they hold the one being replaced
    expect(calls).toEqual([])
    expect(screen.queryByLabelText("Setup key")).not.toBeInTheDocument()
    const go = screen.getByRole("button", { name: "Continue" })
    expect(go).toBeDisabled()
    await userEvent.type(screen.getByLabelText("6-digit code"), "654321")
    await userEvent.click(go)
    expect(await screen.findByLabelText("Setup key")).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText("6-digit code"), "123456")
    await userEvent.click(screen.getByRole("button", { name: "Replace it" }))
    expect(await screen.findByRole("list", { name: "Recovery codes" })).toBeInTheDocument()
    expect(calls).toEqual(["begin:654321", "confirm:123456"])
  })

  it("a wrong current code is refused in the server's words and no new key is shown", async () => {
    const { a } = secApi(
      { enrolled: true, required: true, recovery_codes_left: 9 },
      {
        begin: async () => {
          throw new ApiError(422, "That code did not work")
        },
      },
    )
    render(<SecurityPanel api={a} who="you" />)
    await userEvent.click(await screen.findByRole("button", { name: "Replace my authenticator" }))
    await userEvent.type(screen.getByLabelText("6-digit code"), "000000")
    await userEvent.click(screen.getByRole("button", { name: "Continue" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("That code did not work")
    expect(screen.queryByLabelText("Setup key")).not.toBeInTheDocument()
  })

  it("setting one up for the first time asks for no code (there is nothing yet to prove)", async () => {
    const { a, calls } = secApi({ enrolled: false, required: false, recovery_codes_left: 0 })
    render(<SecurityPanel api={a} who="you" />)
    await userEvent.click(await screen.findByRole("button", { name: "Set up an authenticator" }))
    expect(await screen.findByLabelText("Setup key")).toBeInTheDocument()
    expect(calls).toEqual(["begin"])
  })

  it("new recovery codes need a current code from the authenticator", async () => {
    const { a, calls } = secApi({ enrolled: true, required: true, recovery_codes_left: 9 })
    render(<SecurityPanel api={a} who="you" />)
    await userEvent.click(await screen.findByRole("button", { name: "Get new recovery codes" }))
    const go = screen.getByRole("button", { name: "Get new codes" })
    expect(go).toBeDisabled()
    await userEvent.type(screen.getByLabelText("6-digit code"), "654321")
    await userEvent.click(go)
    expect(await screen.findByRole("list", { name: "Recovery codes" })).toBeInTheDocument()
    expect(calls).toEqual(["new:654321"])
  })

  it("a refusal is shown in the server's words and nothing is pretended", async () => {
    const { a } = secApi(
      { enrolled: true, required: false, recovery_codes_left: 9 },
      {
        newCodes: async () => {
          throw new ApiError(422, "That code did not work")
        },
      },
    )
    render(<SecurityPanel api={a} who="you" />)
    await userEvent.click(await screen.findByRole("button", { name: "Get new recovery codes" }))
    await userEvent.type(screen.getByLabelText("6-digit code"), "000000")
    await userEvent.click(screen.getByRole("button", { name: "Get new codes" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("That code did not work")
    expect(screen.queryByRole("list", { name: "Recovery codes" })).not.toBeInTheDocument()
  })

  it("a viewer can read it and has nothing to press", async () => {
    const { a } = secApi({ enrolled: false, required: false, recovery_codes_left: 0 })
    render(<SecurityPanel api={a} canChange={false} who="you" />)
    expect(await screen.findByText("Not set up")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: /Set up an authenticator|Replace my authenticator/ })).not.toBeInTheDocument()
    expect(screen.getByText(/can read this but not change it/)).toBeInTheDocument()
  })

  it("a failure to read it is said, not shown as an empty screen", async () => {
    const { a } = secApi(undefined, {
      status: async () => {
        throw new ApiError(500, "the server hit an error")
      },
    })
    render(<SecurityPanel api={a} who="you" />)
    expect(await screen.findByRole("alert")).toHaveTextContent("the server hit an error")
  })
})

describe("the owner's reset of a colleague's second factor", () => {
  let fx: ReturnType<typeof fakeFetch>
  const install = (routes: Parameters<typeof fakeFetch>[0]) => {
    fx = fakeFetch(routes)
    vi.stubGlobal("fetch", vi.fn(fx.impl))
  }
  const as = (role: Role) => ({ wrapper: sessionWrapper(role) })
  beforeEach(() => setCsrfCookie("csrf-1"))
  afterEach(() => vi.unstubAllGlobals())
  const person = (over: Partial<TeamUser>): TeamUser => ({
    id: "u1",
    email: "owner@example.test",
    role: "owner",
    can_release: false,
    is_active: true,
    last_login_at: null,
    created_at: "2026-01-01T00:00:00Z",
    mfa_enrolled: true,
    mfa_required: true,
    ...over,
  })
  const users = [person({}), person({ id: "u2", email: "second@acme.test", role: "owner" }), person({ id: "u3", email: "new@acme.test", role: "approver", mfa_enrolled: false, mfa_required: true, can_release: true })]

  it("shows who has a factor, who must and has not, and offers a reset only for someone else who has one", async () => {
    install({ "GET /api/tenant/users": [200, { users }] })
    render(<TeamTab />, as("owner"))
    await screen.findByText("second@acme.test")
    expect(screen.getAllByText("Set up").length).toBe(2)
    expect(screen.getByText("Required, not set up")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Reset the second factor of owner@example.test" })).not.toBeInTheDocument() // not one's own
    expect(screen.queryByRole("button", { name: "Reset the second factor of new@acme.test" })).not.toBeInTheDocument() // nothing to reset
    expect(screen.getByRole("button", { name: "Reset the second factor of second@acme.test" })).toBeInTheDocument()
  })

  it("asks why, says what will happen and that support cannot do it, then resets with the reason", async () => {
    install({
      "GET /api/tenant/users": [200, { users }],
      "POST /api/tenant/users/u2/mfa/reset": [200, { reset: true, had_second_factor: true }],
    })
    render(<TeamTab />, as("owner"))
    await userEvent.click(await screen.findByRole("button", { name: "Reset the second factor of second@acme.test" }))
    const dialog = await screen.findByRole("alertdialog")
    expect(within(dialog).getByText(/Platform support cannot do this/)).toBeInTheDocument()
    expect(within(dialog).getByText(/lost their phone/)).toBeInTheDocument()
    const confirm = within(dialog).getByRole("button", { name: "Reset second factor" })
    expect(confirm).toBeDisabled() // a reason is needed
    await userEvent.type(within(dialog).getByLabelText(/Why/), "lost phone, called back")
    await userEvent.click(confirm)
    await waitFor(() => expect(fx.calls.some((c) => c.method === "POST" && c.url.endsWith("/mfa/reset"))).toBe(true))
    const call = fx.calls.find((c) => c.url.endsWith("/mfa/reset"))!
    expect(call.body).toEqual({ reason: "lost phone, called back" })
    expect(call.headers["X-CSRF-Token"]).toBe("csrf-1")
  })

  it("a refusal stays on screen in the server's words", async () => {
    install({
      "GET /api/tenant/users": [200, { users }],
      "POST /api/tenant/users/u2/mfa/reset": [403, { detail: "Owner role required" }],
    })
    render(<TeamTab />, as("owner"))
    await userEvent.click(await screen.findByRole("button", { name: "Reset the second factor of second@acme.test" }))
    const dialog = await screen.findByRole("alertdialog")
    await userEvent.type(within(dialog).getByLabelText(/Why/), "because")
    await userEvent.click(within(dialog).getByRole("button", { name: "Reset second factor" }))
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Owner role required")
  })

  it("an approver sees the column but gets no reset button", async () => {
    install({ "GET /api/tenant/users": [200, { users }] })
    render(<TeamTab />, as("approver"))
    await screen.findByText("second@acme.test")
    expect(screen.queryByRole("button", { name: /Reset the second factor/ })).not.toBeInTheDocument()
  })
})
