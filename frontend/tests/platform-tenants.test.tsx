import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { T1, T2, setCsrfCookie, showPlatform, signedIn, tenant } from "./platform-fake"

beforeEach(() => setCsrfCookie("csrf-abc"))
afterEach(() => {
  setCsrfCookie(null)
  window.location.hash = ""
  vi.unstubAllGlobals()
})

describe("businesses: list", () => {
  it("states whether each business is active or suspended in words, with the reason", async () => {
    signedIn({
      "GET /platform/tenants": {
        status: 200,
        body: { tenants: [T1, tenant({ id: "t-2", name: "Birch Inc", slug: "birch", status: "suspended", suspended_at: "2026-02-01T10:00:00Z", suspended_reason: "Unpaid invoice" })] },
      },
    })
    showPlatform()
    const acme = (await screen.findByText("Acme Ltd")).closest("tr")!
    expect(within(acme).getByText("Active")).toBeInTheDocument()
    expect(within(acme).getByRole("button", { name: "Suspend Acme Ltd" })).toBeInTheDocument()
    const birch = screen.getByText("Birch Inc").closest("tr")!
    expect(within(birch).getByText("Suspended")).toBeInTheDocument()
    expect(birch).toHaveTextContent("Reason: Unpaid invoice")
    expect(within(birch).getByRole("button", { name: "Resume Birch Inc" })).toBeInTheDocument()
  })

  it("shows a failure to load as an error with the server's words, never as 'no businesses'", async () => {
    signedIn({ "GET /platform/tenants": { status: 500, body: { detail: "database unavailable" } } })
    showPlatform()
    expect(await screen.findByRole("alert")).toHaveTextContent("database unavailable")
    expect(screen.queryByText("No businesses yet")).not.toBeInTheDocument()
  })
})

describe("businesses: suspend and resume", () => {
  it("says exactly what suspending does, requires a reason, and sends once however often it is clicked", async () => {
    let release!: () => void
    const gate = new Promise<void>((r) => (release = r))
    const server = signedIn({
      "POST /platform/tenants/t-1/suspend": async () => {
        await gate
        return { status: 200, body: { tenant: tenant({ status: "suspended", suspended_reason: "Unpaid invoice" }) } }
      },
    })
    showPlatform()
    await userEvent.click(await screen.findByRole("button", { name: "Suspend Acme Ltd" }))

    const dialog = await screen.findByRole("alertdialog")
    expect(dialog).toHaveTextContent("stops all of its jobs and sends and locks its users out")
    const confirm = within(dialog).getByRole("button", { name: "Suspend business" })
    expect(confirm).toBeDisabled() // no reason yet

    await userEvent.type(within(dialog).getByLabelText(/Reason/), "ab")
    expect(confirm).toBeDisabled() // too short
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "c  ")
    expect(confirm).toBeEnabled()
    await userEvent.clear(within(dialog).getByLabelText(/Reason/))
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "  Unpaid invoice  ")

    await userEvent.dblClick(confirm) // a double click while the server is still working
    release()
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument())

    const posts = server.to("POST", "/platform/tenants/t-1/suspend")
    expect(posts).toHaveLength(1)
    expect(posts[0].body).toEqual({ reason: "Unpaid invoice" })
    expect(posts[0].headers["X-CSRF-Token"]).toBe("csrf-abc")
  })

  it("keeps the dialog open and shows the server's refusal (already suspended)", async () => {
    signedIn({ "POST /platform/tenants/t-1/suspend": { status: 409, body: { detail: "Tenant is already suspended" } } })
    showPlatform()
    await userEvent.click(await screen.findByRole("button", { name: "Suspend Acme Ltd" }))
    const dialog = await screen.findByRole("alertdialog")
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "Because")
    await userEvent.click(within(dialog).getByRole("button", { name: "Suspend business" }))
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Tenant is already suspended")
    expect(screen.getByRole("alertdialog")).toBeInTheDocument()
  })

  it("does not send anything when the suspend dialog is cancelled", async () => {
    const server = signedIn()
    showPlatform()
    await userEvent.click(await screen.findByRole("button", { name: "Suspend Acme Ltd" }))
    await userEvent.click(await screen.findByRole("button", { name: "Cancel" }))
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument())
    expect(server.calls.filter((c) => c.method === "POST")).toHaveLength(0)
  })

  it("resumes after a confirmation, with the CSRF header", async () => {
    const server = signedIn({
      "GET /platform/tenants": { status: 200, body: { tenants: [tenant({ id: "t-2", name: "Birch Inc", slug: "birch", status: "suspended", suspended_reason: "x y z" })] } },
      "POST /platform/tenants/t-2/resume": { status: 200, body: { tenant: T2 } },
    })
    showPlatform()
    await userEvent.click(await screen.findByRole("button", { name: "Resume Birch Inc" }))
    const dialog = await screen.findByRole("alertdialog")
    expect(dialog).toHaveTextContent(/sign in again/)
    await userEvent.click(within(dialog).getByRole("button", { name: "Resume business" }))
    await waitFor(() => expect(server.to("POST", "/platform/tenants/t-2/resume")).toHaveLength(1))
    expect(server.to("POST", "/platform/tenants/t-2/resume")[0].headers["X-CSRF-Token"]).toBe("csrf-abc")
  })
})

describe("businesses: create", () => {
  it("tells the operator a new business starts safe", async () => {
    signedIn()
    showPlatform()
    const form = await screen.findByRole("form", { name: "Create a business" })
    expect(form).toHaveTextContent(/dry-run is ON/)
    expect(form).toHaveTextContent(/every budget is 0/)
    expect(form).toHaveTextContent(/no channels/)
    expect(form).toHaveTextContent(/knowledge base is empty/)
  })

  it("refuses an owner email without a password (and the reverse) before anything is sent", async () => {
    const server = signedIn()
    showPlatform()
    await screen.findByText("Acme Ltd")
    await userEvent.type(screen.getByLabelText("Business name"), "Cedar Co")
    await userEvent.type(screen.getByLabelText("Short name (slug)"), "cedar")
    await userEvent.type(screen.getByLabelText(/Owner email/), "owner@cedar.test")
    await userEvent.click(screen.getByRole("button", { name: "Create business" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("Give both the owner's email and the owner's password, or neither.")

    await userEvent.clear(screen.getByLabelText(/Owner email/))
    await userEvent.type(screen.getByLabelText(/Owner starting password/), "Longer-password-1")
    await userEvent.click(screen.getByRole("button", { name: "Create business" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("Give both the owner's email and the owner's password, or neither.")
    expect(server.calls.filter((c) => c.method === "POST")).toHaveLength(0)
  })

  it("refuses a malformed slug before anything is sent", async () => {
    const server = signedIn()
    showPlatform()
    await screen.findByText("Acme Ltd")
    await userEvent.type(screen.getByLabelText("Business name"), "Cedar Co")
    await userEvent.type(screen.getByLabelText("Short name (slug)"), "Cedar Co")
    await userEvent.click(screen.getByRole("button", { name: "Create business" }))
    expect(await screen.findByRole("alert")).toHaveTextContent(/lowercase letters, digits and hyphens/)
    expect(server.calls.filter((c) => c.method === "POST")).toHaveLength(0)
  })

  it("creates a business with no owner when both owner fields are empty, and lists it", async () => {
    let created = false
    const server = signedIn({
      "GET /platform/tenants": () => ({
        status: 200,
        body: { tenants: created ? [T1, tenant({ id: "t-3", slug: "cedar", name: "Cedar Co" })] : [T1] },
      }),
      "POST /platform/tenants": () => {
        created = true
        return { status: 201, body: { tenant: tenant({ id: "t-3", slug: "cedar", name: "Cedar Co" }) } }
      },
    })
    showPlatform()
    await screen.findByText("Acme Ltd")
    await userEvent.type(screen.getByLabelText("Business name"), "  Cedar Co ")
    await userEvent.type(screen.getByLabelText("Short name (slug)"), "cedar")
    await userEvent.click(screen.getByRole("button", { name: "Create business" }))
    expect(await screen.findByText(/Created business/)).toHaveTextContent("Cedar Co")
    const post = server.to("POST", "/platform/tenants")[0]
    expect(post.body).toEqual({ slug: "cedar", name: "Cedar Co" })
    expect(post.headers["X-CSRF-Token"]).toBe("csrf-abc")
    await waitFor(() => expect(screen.getAllByText("Cedar Co").length).toBeGreaterThan(0))
  })

  it("sends both owner fields together and still shows the server's 422 (a weak password)", async () => {
    const server = signedIn({
      "POST /platform/tenants": {
        status: 422,
        body: { detail: [{ loc: ["body", "owner_password"], msg: "Password must be at least 12 characters", type: "value_error" }] },
      },
    })
    showPlatform()
    await screen.findByText("Acme Ltd")
    await userEvent.type(screen.getByLabelText("Business name"), "Cedar Co")
    await userEvent.type(screen.getByLabelText("Short name (slug)"), "cedar")
    await userEvent.type(screen.getByLabelText(/Owner email/), "owner@cedar.test")
    await userEvent.type(screen.getByLabelText(/Owner starting password/), "weak")
    await userEvent.click(screen.getByRole("button", { name: "Create business" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("owner_password: Password must be at least 12 characters")
    expect(server.to("POST", "/platform/tenants")[0].body).toEqual({
      slug: "cedar",
      name: "Cedar Co",
      owner_email: "owner@cedar.test",
      owner_password: "weak",
    })
    // what was typed is kept so it can be corrected
    expect(screen.getByLabelText("Business name")).toHaveValue("Cedar Co")
  })
})
