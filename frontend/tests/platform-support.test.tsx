import { screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { setCsrfCookie, showPlatform, signedIn } from "./platform-fake"

const NO_GRANT = "This business has not given the platform access to its data (no active support grant)."

beforeEach(() => setCsrfCookie("csrf-abc"))
afterEach(() => {
  setCsrfCookie(null)
  window.location.hash = ""
  vi.unstubAllGlobals()
})

describe("support access", () => {
  it("shows 'no active support grant' as the normal state: the server's words, no alarm", async () => {
    signedIn({ "GET /platform/support/t-1/bids": { status: 403, body: { detail: NO_GRANT } } })
    showPlatform("#/support/t-1")
    expect(await screen.findByTestId("no-grant-detail")).toHaveTextContent(NO_GRANT)
    expect(screen.getByText(/This is normal/)).toBeInTheDocument()
    expect(screen.queryByRole("alert")).not.toBeInTheDocument() // not an error banner
    expect(screen.queryByText(/recorded in the business/)).not.toBeInTheDocument()
    expect(screen.getByRole("heading", { name: "Support: Acme Ltd" })).toBeInTheDocument()
  })

  it("shows the business's bids read-only, and says the access was recorded in both audit logs", async () => {
    const server = signedIn({
      "GET /platform/support/t-1/bids": {
        status: 200,
        body: { bids: [{ id: "b-1", title: "Janitorial services", stage: "drafting", closing_at: "2026-06-01" }] },
      },
    })
    showPlatform("#/support/t-1")
    expect(await screen.findByText("Janitorial services")).toBeInTheDocument()
    expect(screen.getByText(/recorded in the business's audit log and in the platform's audit log/)).toBeInTheDocument()
    expect(screen.getByText(/read-only/)).toBeInTheDocument()
    // the screen has no way to change anything
    expect(screen.queryByRole("button", { name: /save|delete|edit|approve/i })).not.toBeInTheDocument()
    expect(server.calls.every((c) => c.method === "GET")).toBe(true)
  })

  it("loads the business's audit log and the export only when asked, as reads", async () => {
    const server = signedIn({
      "GET /platform/support/t-1/bids": { status: 200, body: { bids: [] } },
      "GET /platform/support/t-1/audit": { status: 200, body: { events: [{ seq: 7, event_type: "bid.created", actor: "owner@acme.test" }] } },
      "GET /platform/tenants/t-1/export": { status: 200, body: { bids: [], company: { name: "Acme" } } },
    })
    showPlatform("#/support/t-1")
    expect(await screen.findByText("This business has no bids")).toBeInTheDocument()
    expect(server.to("GET", "/platform/support/t-1/audit")).toHaveLength(0)
    expect(server.to("GET", "/platform/tenants/t-1/export")).toHaveLength(0)

    await userEvent.click(screen.getByRole("button", { name: "The business's audit log" }))
    expect(await screen.findByText("bid.created")).toBeInTheDocument()

    await userEvent.click(screen.getByRole("button", { name: "Export" }))
    expect(await screen.findByLabelText("Export contents")).toHaveTextContent('"name": "Acme"')
    expect(server.calls.every((c) => c.method === "GET")).toBe(true)
    for (const c of server.calls) expect(c.headers).not.toHaveProperty("X-CSRF-Token")
  })

  it("shows a real failure (not a missing grant) as an error with a retry", async () => {
    signedIn({ "GET /platform/support/t-1/bids": { status: 500, body: { detail: "support query failed" } } })
    showPlatform("#/support/t-1")
    expect(await screen.findByRole("alert")).toHaveTextContent("support query failed")
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument()
    expect(screen.queryByTestId("no-grant-detail")).not.toBeInTheDocument()
  })

  it("lists the businesses to choose from when no business is chosen, and fetches no business data", async () => {
    const server = signedIn()
    showPlatform("#/support")
    const link = await screen.findByRole("link", { name: "Open support view for Birch Inc" })
    expect(link).toHaveAttribute("href", "#/support/t-2")
    await waitFor(() => expect(screen.getByText(/Every look at a business's data is recorded/)).toBeInTheDocument())
    expect(server.calls.some((c) => c.path.includes("/support/"))).toBe(false)
  })
})
