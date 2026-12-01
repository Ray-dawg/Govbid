import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { parsePlatformHash } from "@/components/platform/route"
import { FakeServer, STAFF, T1, T2, setCsrfCookie, showPlatform } from "./platform-fake"

beforeEach(() => setCsrfCookie("csrf-abc"))
afterEach(() => {
  setCsrfCookie(null)
  window.location.hash = ""
  vi.unstubAllGlobals()
})

const signedOutRoutes = {
  "GET /platform/auth/me": { status: 401, body: { detail: "Not authenticated" } },
}

describe("platform area: shell and sign-in", () => {
  it("shows the Platform administration banner and its own sign-in when nobody is signed in", async () => {
    new FakeServer(signedOutRoutes).install()
    showPlatform()
    expect(await screen.findByRole("heading", { name: "Platform staff sign-in" })).toBeInTheDocument()
    expect(screen.getByText("Platform administration")).toBeInTheDocument()
    expect(screen.getByLabelText("Password")).toHaveAttribute("type", "password")
    expect(screen.queryByRole("navigation", { name: "Platform administration" })).not.toBeInTheDocument()
  })

  it("signs in, shows the screens, and keeps no token in sessionStorage or localStorage", async () => {
    const server = new FakeServer({
      ...signedOutRoutes,
      "POST /platform/auth/login": { status: 200, body: { expires_at: "2099-01-01T00:00:00Z", csrf_token: "body-token", staff: STAFF } },
      "GET /platform/tenants": { status: 200, body: { tenants: [T1] } },
    }).install()
    showPlatform()
    await userEvent.type(await screen.findByLabelText("Email"), "ops@platform.test")
    await userEvent.type(screen.getByLabelText("Password"), "correct horse")
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }))

    expect(await screen.findByText("Acme Ltd")).toBeInTheDocument()
    expect(screen.getByText(/Signed in as/)).toHaveTextContent("ops@platform.test")
    expect(server.to("POST", "/platform/auth/login")[0].body).toEqual({ email: "ops@platform.test", password: "correct horse" })
    expect(window.sessionStorage.length).toBe(0)
    expect(window.localStorage.length).toBe(0)
    expect(JSON.stringify(Object.entries(window.sessionStorage))).not.toContain("body-token")
  })

  it("explains a wrong password in the server's words and stays on the sign-in screen", async () => {
    new FakeServer({
      ...signedOutRoutes,
      "POST /platform/auth/login": { status: 401, body: { detail: "Invalid email or password" } },
    }).install()
    showPlatform()
    await userEvent.type(await screen.findByLabelText("Email"), "ops@platform.test")
    await userEvent.type(screen.getByLabelText("Password"), "nope")
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid email or password")
    expect(screen.getByRole("heading", { name: "Platform staff sign-in" })).toBeInTheDocument()
  })

  it("does not call a server failure at start-up 'signed out': it says what happened and offers a retry", async () => {
    new FakeServer({ "GET /platform/auth/me": { status: 503, body: { detail: "The platform is down for maintenance" } } }).install()
    showPlatform()
    expect(await screen.findByRole("alert")).toHaveTextContent("The platform is down for maintenance")
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument()
    expect(screen.queryByLabelText("Password")).not.toBeInTheDocument()
  })

  it("goes back to sign-in with a notice when the session ends in the middle of the work", async () => {
    new FakeServer({
      "GET /platform/auth/me": { status: 200, body: STAFF },
      "GET /platform/tenants": { status: 401, body: { detail: "Not authenticated" } },
    }).install()
    showPlatform()
    expect(await screen.findByRole("heading", { name: "Platform staff sign-in" })).toBeInTheDocument()
    expect(screen.getByText("Your platform session has ended. Sign in again.")).toBeInTheDocument()
  })

  it("signs out with the CSRF header and returns to sign-in", async () => {
    const server = new FakeServer({
      "GET /platform/auth/me": { status: 200, body: STAFF },
      "GET /platform/tenants": { status: 200, body: { tenants: [T1, T2] } },
      "POST /platform/auth/logout": { status: 200, body: {} },
    }).install()
    showPlatform()
    await userEvent.click(await screen.findByRole("button", { name: "Sign out" }))
    expect(await screen.findByRole("heading", { name: "Platform staff sign-in" })).toBeInTheDocument()
    expect(server.to("POST", "/platform/auth/logout")[0].headers["X-CSRF-Token"]).toBe("csrf-abc")
  })

  it("stays signed in and says why when sign-out is refused", async () => {
    new FakeServer({
      "GET /platform/auth/me": { status: 200, body: STAFF },
      "GET /platform/tenants": { status: 200, body: { tenants: [T1] } },
      "POST /platform/auth/logout": { status: 500, body: { detail: "Could not end the session" } },
    }).install()
    showPlatform()
    await userEvent.click(await screen.findByRole("button", { name: "Sign out" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not end the session")
    expect(screen.getByRole("navigation", { name: "Platform administration" })).toBeInTheDocument()
  })

  it("navigates between the screens with the hash, and marks the current one", async () => {
    new FakeServer({
      "GET /platform/auth/me": { status: 200, body: STAFF },
      "GET /platform/tenants": { status: 200, body: { tenants: [T1] } },
      "GET /platform/health": { status: 200, body: { tenants: [] } },
    }).install()
    showPlatform("#/tenants")
    const nav = await screen.findByRole("navigation", { name: "Platform administration" })
    expect(within(nav).getByRole("link", { name: "Businesses" })).toHaveAttribute("aria-current", "page")
    window.location.hash = "#/health"
    window.dispatchEvent(new HashChangeEvent("hashchange"))
    await waitFor(() => expect(within(nav).getByRole("link", { name: "Health" })).toHaveAttribute("aria-current", "page"))
    expect(await screen.findByText("No businesses to report on")).toBeInTheDocument()
  })

  it("reads routes, including a support route with a tenant id, and falls back to the businesses list", () => {
    expect(parsePlatformHash("#/usage")).toEqual({ page: "usage", arg: null })
    expect(parsePlatformHash("#/support/t-1")).toEqual({ page: "support", arg: "t-1" })
    expect(parsePlatformHash("#/nonsense")).toEqual({ page: "tenants", arg: null })
    expect(parsePlatformHash("")).toEqual({ page: "tenants", arg: null })
  })
})
