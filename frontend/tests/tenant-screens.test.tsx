import { render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { OnboardingCard, safeWhere } from "@/components/onboarding-card"
import { ChannelsTab } from "@/components/settings/channels-tab"
import { ExportTab } from "@/components/settings/export-tab"
import { PreferencesTab } from "@/components/settings/preferences-tab"
import { SupportTab } from "@/components/settings/support-tab"
import { TeamTab } from "@/components/settings/team-tab"
import type { ChannelState, Onboarding, SupportGrant, TeamUser, TenantSettings } from "@/lib/tenant-types"
import type { Role } from "@/lib/types"
import { fakeFetch, sessionWrapper, setCsrfCookie } from "./helpers"

// The business-level screens, driven as a person would, against a faked HTTP boundary. What each sends, and what
// each shows when the server refuses, is checked in the server's own words.

let fx: ReturnType<typeof fakeFetch>
function install(routes: Parameters<typeof fakeFetch>[0]) {
  fx = fakeFetch(routes)
  vi.stubGlobal("fetch", vi.fn(fx.impl))
}
const as = (role: Role) => ({ wrapper: sessionWrapper(role) })

beforeEach(() => setCsrfCookie("csrf-1"))
afterEach(() => vi.unstubAllGlobals())

// ------------------------------------------------------------------------------------------ onboarding

const item = (over: Partial<Onboarding["items"][number]>) => ({
  key: "k",
  label: "Label",
  done: false,
  required: true,
  detail: "Detail text",
  where: "#/company",
  ...over,
})

describe("onboarding checklist", () => {
  it("is shown while a required step is missing: each step in words, with its detail and a link to where it is fixed", async () => {
    install({
      "GET /api/tenant/onboarding": [
        200,
        {
          ready_to_bid: false,
          items: [
            item({ key: "legal", label: "Legal name verified", done: true, detail: "Acme Ltd is verified", where: "#/company" }),
            item({ key: "mailbox", label: "Bid mailbox", done: false, detail: "No bid mailbox is set up", where: "#/settings?tab=channels" }),
            item({ key: "alerts", label: "Alert recipients", done: false, required: false, detail: "Nobody is told by email", where: "#/settings" }),
          ],
        },
      ],
    })
    render(<OnboardingCard />, as("owner"))
    expect(await screen.findByText("Finish setting up this business")).toBeInTheDocument()
    expect(screen.getByRole("status")).toHaveTextContent("1 required step is not done yet")
    const done = screen.getByText("Legal name verified").closest("li")!
    expect(within(done).getByText("Done")).toBeInTheDocument()
    expect(within(done).getByText("Acme Ltd is verified")).toBeInTheDocument()
    const todo = screen.getByText("Bid mailbox").closest("li")!
    expect(within(todo).getByText("Not yet")).toBeInTheDocument()
    expect(within(todo).getByText("No bid mailbox is set up")).toBeInTheDocument()
    expect(within(todo).getByRole("link", { name: "Go there" })).toHaveAttribute("href", "#/settings?tab=channels")
    const optional = screen.getByText("Alert recipients").closest("li")!
    expect(within(optional).getByText("optional")).toBeInTheDocument()
  })

  it("disappears once every required step is done", async () => {
    install({ "GET /api/tenant/onboarding": [200, { ready_to_bid: true, items: [item({ done: true }), item({ key: "opt", required: false, done: false })] }] })
    render(<OnboardingCard />, as("owner"))
    await waitFor(() => expect(fx.calls.length).toBe(1))
    await waitFor(() => expect(screen.queryByText(/Checking setup/)).not.toBeInTheDocument())
    expect(screen.queryByText("Finish setting up this business")).not.toBeInTheDocument()
  })

  it("a failed read is said in the server's words, never an empty card", async () => {
    install({ "GET /api/tenant/onboarding": [500, { detail: "the checklist broke" }] })
    render(<OnboardingCard />, as("owner"))
    expect(await screen.findByRole("alert")).toHaveTextContent("the checklist broke")
  })

  it("only links to in-app routes: a value from the server is never put into an href unchecked", () => {
    expect(safeWhere("#/company")).toBe("#/company")
    expect(safeWhere("#/settings?tab=team")).toBe("#/settings?tab=team")
    expect(safeWhere("javascript:alert(1)")).toBeNull()
    expect(safeWhere("https://evil.test")).toBeNull()
    expect(safeWhere(null)).toBeNull()
  })
})

// ------------------------------------------------------------------------------------------ team

const team = (over: Partial<TeamUser>): TeamUser => ({
  id: "u1",
  email: "owner@acme.test",
  role: "owner",
  can_release: false,
  is_active: true,
  last_login_at: null,
  created_at: "2026-01-01T00:00:00Z",
  ...over,
})

describe("team", () => {
  const users = [team({}), team({ id: "u2", email: "viewer@acme.test", role: "viewer", last_login_at: "2026-11-30T10:00:00Z" })]

  it("everyone signed in may read it, and a non-owner gets no way to change it", async () => {
    install({ "GET /api/tenant/users": [200, { users }] })
    render(<TeamTab />, as("approver"))
    expect(await screen.findByText("viewer@acme.test")).toBeInTheDocument()
    expect(screen.getByText(/Only an owner can do this/)).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Deactivate" })).not.toBeInTheDocument()
    expect(screen.queryByLabelText(/Role of/)).not.toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Add person" })).not.toBeInTheDocument()
    expect(screen.queryByLabelText("Starting password")).not.toBeInTheDocument()
  })

  it("an owner changes a role with PATCH, and the CSRF header goes with it", async () => {
    install({
      "GET /api/tenant/users": [200, { users }],
      "PATCH /api/tenant/users/u2": [200, { user: team({ id: "u2", role: "approver" }) }],
    })
    render(<TeamTab />, as("owner"))
    await userEvent.selectOptions(await screen.findByLabelText("Role of viewer@acme.test"), "approver")
    await waitFor(() => expect(fx.calls.some((c) => c.method === "PATCH")).toBe(true))
    const patch = fx.calls.find((c) => c.method === "PATCH")!
    expect(patch.body).toEqual({ role: "approver" })
    expect(patch.headers["X-CSRF-Token"]).toBe("csrf-1")
  })

  it("removing the last active owner is refused by the server, and its words are shown", async () => {
    const detail = "A business must keep at least one active owner."
    install({
      "GET /api/tenant/users": [200, { users }],
      "PATCH /api/tenant/users/u1": [409, { detail }],
    })
    render(<TeamTab />, as("owner"))
    const row = (await screen.findByText("owner@acme.test")).closest("tr")!
    await userEvent.click(within(row).getByRole("button", { name: "Deactivate" }))
    expect(await screen.findByRole("alert")).toHaveTextContent(detail)
    expect(fx.calls.find((c) => c.method === "PATCH")!.body).toEqual({ is_active: false })
    // the row still says Active: nothing was pretended
    expect(within(row).getByText("Active")).toBeInTheDocument()
  })

  it("adds a person: the password is write-only, sent once, and cleared at once", async () => {
    install({
      "GET /api/tenant/users": [200, { users }],
      "POST /api/tenant/users": [201, { user: team({ id: "u3", email: "new@acme.test", role: "approver" }) }],
    })
    render(<TeamTab />, as("owner"))
    await screen.findByText("viewer@acme.test")
    await userEvent.type(screen.getByLabelText("Email"), "new@acme.test")
    const pw = screen.getByLabelText("Starting password")
    expect(pw).toHaveAttribute("type", "password")
    await userEvent.type(pw, "a-long-enough-password")
    await userEvent.selectOptions(screen.getByLabelText("Role"), "approver")
    await userEvent.click(screen.getByRole("button", { name: "Add person" }))
    await waitFor(() => expect(fx.calls.some((c) => c.method === "POST")).toBe(true))
    expect(fx.calls.find((c) => c.method === "POST")!.body).toEqual({ email: "new@acme.test", password: "a-long-enough-password", role: "approver" })
    await waitFor(() => expect(screen.getByLabelText("Starting password")).toHaveValue(""))
    expect(document.body.textContent).not.toContain("a-long-enough-password")
  })

  it("a weak password is refused with the server's 422 words, and the form keeps what was typed", async () => {
    const detail = "Password must be at least 12 characters and contain letters."
    install({
      "GET /api/tenant/users": [200, { users }],
      "POST /api/tenant/users": [422, { detail }],
    })
    render(<TeamTab />, as("owner"))
    await screen.findByText("viewer@acme.test")
    await userEvent.type(screen.getByLabelText("Email"), "new@acme.test")
    await userEvent.type(screen.getByLabelText("Starting password"), "short")
    await userEvent.click(screen.getByRole("button", { name: "Add person" }))
    expect(await screen.findByRole("alert")).toHaveTextContent(detail)
    expect(screen.getByLabelText("Email")).toHaveValue("new@acme.test")
  })
})

// ------------------------------------------------------------------------------------------ channels

const channel = (over: Partial<ChannelState> = {}): ChannelState => ({
  configured: false,
  enabled: false,
  config: {},
  secret_set: false,
  updated_at: null,
  updated_by: null,
  ...over,
})
const SECRET = "hunter2-not-for-display"

describe("mailboxes and alerts", () => {
  const bid = channel({
    configured: true,
    enabled: true,
    secret_set: true,
    updated_at: "2026-11-01T00:00:00Z",
    updated_by: "owner@acme.test",
    config: { host: "smtp.acme.test", port: 587, security: "starttls", username: "bids@acme.test", from_address: "bids@acme.test", copy_to: "", sending_domain: "acme.test", legal_name: "Acme Ltd" },
  })

  it("says in words that a password is stored, never fills the password field, and explains the legal name", async () => {
    install({ "GET /api/tenant/channels": [200, { channels: { bid_email: bid, notify: channel(), whatsapp: channel() } }] })
    render(<ChannelsTab />, as("owner"))
    expect(await screen.findByText("A password is stored.")).toBeInTheDocument()
    const pw = screen.getByLabelText("New mailbox password")
    expect(pw).toHaveAttribute("type", "password")
    expect(pw).toHaveValue("")
    expect(screen.getByText(/only ever sent from the\s+mailbox of the business whose legal name is on the package/)).toBeInTheDocument()
    expect(screen.getByLabelText("Legal name of the business")).toHaveValue("Acme Ltd")
  })

  it("says so when no password is stored", async () => {
    install({ "GET /api/tenant/channels": [200, { channels: { bid_email: channel(), notify: channel(), whatsapp: channel() } }] })
    render(<ChannelsTab />, as("owner"))
    expect(await screen.findByText("No password stored.")).toBeInTheDocument()
  })

  it("saving without typing a password leaves the stored one alone (no password key is sent)", async () => {
    install({
      "GET /api/tenant/channels": [200, { channels: { bid_email: bid, notify: channel(), whatsapp: channel() } }],
      "PUT /api/tenant/channels/bid_email": [200, { channel: bid }],
    })
    render(<ChannelsTab />, as("owner"))
    await userEvent.click(await screen.findByRole("button", { name: "Save bid mailbox" }))
    await waitFor(() => expect(fx.calls.some((c) => c.method === "PUT")).toBe(true))
    const put = fx.calls.find((c) => c.method === "PUT")!
    expect(put.body).not.toHaveProperty("password")
    expect(put.body.enabled).toBe(true)
    expect(put.body.config).toMatchObject({ host: "smtp.acme.test", port: 587, security: "starttls", legal_name: "Acme Ltd", from_address: "bids@acme.test" })
    expect(put.headers["X-CSRF-Token"]).toBe("csrf-1")
  })

  it("a new password is sent once and the field is empty afterwards; it is never shown", async () => {
    install({
      "GET /api/tenant/channels": [200, { channels: { bid_email: bid, notify: channel(), whatsapp: channel() } }],
      "PUT /api/tenant/channels/bid_email": [200, { channel: bid }],
    })
    render(<ChannelsTab />, as("owner"))
    await userEvent.type(await screen.findByLabelText("New mailbox password"), SECRET)
    await userEvent.click(screen.getByRole("button", { name: "Save bid mailbox" }))
    await waitFor(() => expect(fx.calls.some((c) => c.method === "PUT")).toBe(true))
    expect(fx.calls.find((c) => c.method === "PUT")!.body.password).toBe(SECRET)
    await waitFor(() => expect(screen.getByLabelText("New mailbox password")).toHaveValue(""))
    expect(document.body.textContent).not.toContain(SECRET)
  })

  it("shows the server's 422 verbatim (an unencrypted remote server) and keeps the form as typed", async () => {
    const detail = "security 'none' is only allowed for a mail server on this machine"
    install({
      "GET /api/tenant/channels": [200, { channels: { bid_email: bid, notify: channel(), whatsapp: channel() } }],
      "PUT /api/tenant/channels/bid_email": [422, { detail }],
    })
    render(<ChannelsTab />, as("owner"))
    await userEvent.selectOptions(await screen.findByLabelText("Connection security"), "none")
    await userEvent.click(screen.getByRole("button", { name: "Save bid mailbox" }))
    expect(await screen.findByText(detail)).toBeInTheDocument()
    expect(screen.getByLabelText("Connection security")).toHaveValue("none")
  })

  it("shows the server's 503 when the platform has no credential encryption key", async () => {
    const detail = "CREDENTIAL_ENCRYPTION_KEY is not set, so a mailbox password cannot be stored or used."
    install({
      "GET /api/tenant/channels": [200, { channels: { bid_email: bid, notify: channel(), whatsapp: channel() } }],
      "PUT /api/tenant/channels/bid_email": [503, { detail }],
    })
    render(<ChannelsTab />, as("owner"))
    await userEvent.type(await screen.findByLabelText("New mailbox password"), SECRET)
    await userEvent.click(screen.getByRole("button", { name: "Save bid mailbox" }))
    expect(await screen.findByText(detail)).toBeInTheDocument()
    expect(document.body.textContent).not.toContain(SECRET)
  })

  it("will not save a mailbox without its legal name", async () => {
    install({ "GET /api/tenant/channels": [200, { channels: { bid_email: channel(), notify: channel(), whatsapp: channel() } }] })
    render(<ChannelsTab />, as("owner"))
    await userEvent.type(await screen.findByLabelText("Mail server"), "smtp.acme.test")
    await userEvent.type(screen.getByLabelText("Send from (address)"), "bids@acme.test")
    expect(screen.getByRole("button", { name: "Save bid mailbox" })).toBeDisabled()
    await userEvent.type(screen.getByLabelText("Legal name of the business"), "Acme Ltd")
    expect(screen.getByRole("button", { name: "Save bid mailbox" })).toBeEnabled()
  })

  it("saves WhatsApp numbers as a list of digit strings", async () => {
    install({
      "GET /api/tenant/channels": [200, { channels: { bid_email: channel(), notify: channel(), whatsapp: channel({ configured: true, config: { numbers: ["15551230000"] } }) } }],
      "PUT /api/tenant/channels/whatsapp": [200, { channel: channel() }],
    })
    render(<ChannelsTab />, as("owner"))
    const box = await screen.findByLabelText("Numbers")
    expect(box).toHaveValue("15551230000")
    await userEvent.type(box, "\n15559998888")
    await userEvent.click(screen.getByRole("button", { name: "Save WhatsApp numbers" }))
    await waitFor(() => expect(fx.calls.some((c) => c.method === "PUT")).toBe(true))
    expect(fx.calls.find((c) => c.method === "PUT")!.body).toEqual({ config: { numbers: ["15551230000", "15559998888"] }, enabled: false })
  })
})

// ------------------------------------------------------------------------------------------ preferences

const prefs: TenantSettings = {
  interest: { departments: ["health canada"], categories: [], keywords: ["software"] },
  min_hours_to_close: null,
  notify_min_severity: null,
  notify_max_per_day: null,
  effective: { min_hours_to_close: 72 },
}

describe("preferences", () => {
  it("shows the filters and the time actually in force, and says empty means everything", async () => {
    install({ "GET /api/tenant/settings": [200, prefs] })
    render(<PreferencesTab />, as("owner"))
    expect(await screen.findByLabelText("Departments")).toHaveValue("health canada")
    expect(screen.getByLabelText("Keywords")).toHaveValue("software")
    expect(screen.getByText(/Empty means everything in scope/)).toBeInTheDocument()
    expect(screen.getByText(/In force now: 72 hours/)).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Save preferences" })).toBeDisabled()
  })

  it("sends only what changed", async () => {
    install({
      "GET /api/tenant/settings": [200, prefs],
      "PUT /api/tenant/settings": [200, { ...prefs, min_hours_to_close: 96 }],
    })
    render(<PreferencesTab />, as("owner"))
    await userEvent.type(await screen.findByLabelText("Least time to close (hours)"), "96")
    await userEvent.click(screen.getByRole("button", { name: "Save preferences" }))
    await waitFor(() => expect(fx.calls.some((c) => c.method === "PUT")).toBe(true))
    expect(fx.calls.find((c) => c.method === "PUT")!.body).toEqual({ min_hours_to_close: 96 })
  })

  it("sends the filters as lists, one entry per line", async () => {
    install({ "GET /api/tenant/settings": [200, prefs], "PUT /api/tenant/settings": [200, prefs] })
    render(<PreferencesTab />, as("owner"))
    await userEvent.type(await screen.findByLabelText("Categories"), "IT services{enter}consulting")
    await userEvent.click(screen.getByRole("button", { name: "Save preferences" }))
    await waitFor(() => expect(fx.calls.some((c) => c.method === "PUT")).toBe(true))
    expect(fx.calls.find((c) => c.method === "PUT")!.body).toEqual({
      interest: { departments: ["health canada"], categories: ["IT services", "consulting"], keywords: ["software"] },
    })
  })

  it("shows the server's 422 explanation when a business asks for less than the platform allows", async () => {
    const detail = "min_hours_to_close must be a whole number of hours from 48 (the platform's floor: a business can ask for more time, never less) to 2160"
    install({ "GET /api/tenant/settings": [200, prefs], "PUT /api/tenant/settings": [422, { detail }] })
    render(<PreferencesTab />, as("owner"))
    await userEvent.type(await screen.findByLabelText("Least time to close (hours)"), "1")
    await userEvent.click(screen.getByRole("button", { name: "Save preferences" }))
    expect(await screen.findByRole("alert")).toHaveTextContent(detail)
  })
})

// ------------------------------------------------------------------------------------------ support access

const grant = (over: Partial<SupportGrant>): SupportGrant => ({
  id: "g1",
  reason: "Help with the mailbox",
  granted_by: "owner@acme.test",
  created_at: "2026-11-30T10:00:00Z",
  expires_at: "2026-12-01T10:00:00Z",
  revoked_at: null,
  active: true,
  ...over,
})

describe("support access", () => {
  it("explains that nobody at the platform can see the bids by default, and that every look is audited", async () => {
    install({ "GET /api/tenant/support-grants": [200, { grants: [] }] })
    render(<SupportTab />, as("owner"))
    expect(await screen.findByText(/By default nobody at the platform can see this business/)).toBeInTheDocument()
    expect(screen.getByText(/read-only, for a limited time/)).toBeInTheDocument()
    expect(screen.getByRole("link", { name: /support entries in the audit log/ })).toHaveAttribute("href", "#/activity?type=support")
    expect(await screen.findByText(/No access has ever been granted/)).toBeInTheDocument()
  })

  it("grants access with a reason and a number of hours (24 by default)", async () => {
    install({
      "GET /api/tenant/support-grants": [200, { grants: [] }],
      "POST /api/tenant/support-grants": [201, { grant: grant({}) }],
    })
    render(<SupportTab />, as("owner"))
    const reason = await screen.findByLabelText("Reason")
    expect(screen.getByRole("button", { name: "Grant support access" })).toBeDisabled()
    await userEvent.type(reason, "Help with the mailbox")
    expect(screen.getByLabelText("For how many hours")).toHaveValue("24")
    await userEvent.click(screen.getByRole("button", { name: "Grant support access" }))
    await waitFor(() => expect(fx.calls.some((c) => c.method === "POST")).toBe(true))
    const post = fx.calls.find((c) => c.method === "POST")!
    expect(post.body).toEqual({ reason: "Help with the mailbox", hours: 24 })
    expect(post.headers["X-CSRF-Token"]).toBe("csrf-1")
  })

  it("will not send hours outside 1 to 168", async () => {
    install({ "GET /api/tenant/support-grants": [200, { grants: [] }] })
    render(<SupportTab />, as("owner"))
    await userEvent.type(await screen.findByLabelText("Reason"), "Help with the mailbox")
    const hours = screen.getByLabelText("For how many hours")
    await userEvent.clear(hours)
    await userEvent.type(hours, "200")
    expect(screen.getByRole("button", { name: "Grant support access" })).toBeDisabled()
  })

  it("revokes an active grant after a confirmation, with DELETE", async () => {
    let revoked = false
    install({
      "GET /api/tenant/support-grants": () => [200, { grants: [revoked ? grant({ active: false, revoked_at: "2026-11-30T11:00:00Z" }) : grant({})] }],
      "DELETE /api/tenant/support-grants/g1": () => {
        revoked = true
        return [200, { revoked: true }]
      },
    })
    render(<SupportTab />, as("owner"))
    await userEvent.click(await screen.findByRole("button", { name: "Revoke" }))
    const dialog = await screen.findByRole("alertdialog")
    expect(fx.calls.some((c) => c.method === "DELETE")).toBe(false) // opening the dialog sent nothing
    await userEvent.click(within(dialog).getByRole("button", { name: "Revoke access" }))
    await waitFor(() => expect(fx.calls.some((c) => c.method === "DELETE")).toBe(true))
    expect(fx.calls.find((c) => c.method === "DELETE")!.headers["X-CSRF-Token"]).toBe("csrf-1")
    expect(await screen.findByText("Revoked")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Revoke" })).not.toBeInTheDocument()
  })

  it("a revoke the server refuses stays open and shows its words", async () => {
    install({
      "GET /api/tenant/support-grants": [200, { grants: [grant({})] }],
      "DELETE /api/tenant/support-grants/g1": [404, { detail: "No active grant with that id" }],
    })
    render(<SupportTab />, as("owner"))
    await userEvent.click(await screen.findByRole("button", { name: "Revoke" }))
    await userEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Revoke access" }))
    expect(await screen.findByText("No active grant with that id")).toBeInTheDocument()
  })
})

// ------------------------------------------------------------------------------------------ export

describe("export", () => {
  it("downloads the JSON as a file and says secrets are left out", async () => {
    const saved = vi.fn()
    URL.createObjectURL = vi.fn(() => "blob:x")
    URL.revokeObjectURL = vi.fn()
    HTMLAnchorElement.prototype.click = function (this: HTMLAnchorElement) {
      saved(this.download)
    }
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.resolve(new Response(JSON.stringify({ counts: { bids: 2 } }), { status: 200 }))),
    )
    render(<ExportTab />, as("owner"))
    expect(screen.getByText(/credentials are left out/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole("button", { name: "Download export" }))
    await waitFor(() => expect(saved).toHaveBeenCalled())
    expect(saved.mock.calls[0][0]).toMatch(/^govbid-export-acme-\d{4}-\d{2}-\d{2}\.json$/)
    expect((fetch as unknown as ReturnType<typeof vi.fn>).mock.calls[0][0]).toBe("/api/tenant/export")
  })

  it("a refusal is shown in the server's words", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(JSON.stringify({ detail: "Owner role required" }), { status: 403 }))))
    render(<ExportTab />, as("owner"))
    await userEvent.click(screen.getByRole("button", { name: "Download export" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("Owner role required")
  })
})

// ------------------------------------------------------------------------------------------ release permission and WhatsApp

describe("who may release a bid", () => {
  const approver = team({ id: "u4", email: "approver@acme.test", role: "approver", can_release: false })
  const users = [team({}), approver, team({ id: "u2", email: "viewer@acme.test", role: "viewer" })]

  it("an owner gives an approver the release permission with one PATCH, and viewers and owners have no checkbox", async () => {
    install({
      "GET /api/tenant/users": [200, { users }],
      "PATCH /api/tenant/users/u4": [200, { user: { ...approver, can_release: true } }],
    })
    render(<TeamTab />, as("owner"))
    const box = await screen.findByLabelText("approver@acme.test may release bids")
    expect(box).not.toBeChecked()
    expect(screen.getByText("Cannot release")).toBeInTheDocument()
    expect(screen.queryByLabelText("viewer@acme.test may release bids")).not.toBeInTheDocument()
    expect(screen.queryByLabelText("owner@acme.test may release bids")).not.toBeInTheDocument()
    expect(screen.getByText("Always")).toBeInTheDocument() // an owner needs no flag
    await userEvent.click(box)
    await waitFor(() => expect(fx.calls.some((c) => c.method === "PATCH")).toBe(true))
    const patch = fx.calls.find((c) => c.method === "PATCH")!
    expect(patch.body).toEqual({ can_release: true })
    expect(patch.headers["X-CSRF-Token"]).toBe("csrf-1")
  })

  it("a non-owner can see who may release but not change it", async () => {
    install({ "GET /api/tenant/users": [200, { users: [team({}), { ...approver, can_release: true }] }] })
    render(<TeamTab />, as("approver"))
    expect(await screen.findByText("May release")).toBeInTheDocument()
    expect(screen.queryByLabelText(/may release bids/)).not.toBeInTheDocument()
  })
})

describe("WhatsApp when the platform has it off", () => {
  const off = channel({ platform_available: false })

  it("shows no WhatsApp number fields and says alerts go by email only", async () => {
    install({ "GET /api/tenant/channels": [200, { channels: { bid_email: channel(), notify: channel(), whatsapp: off } }] })
    render(<ChannelsTab />, as("owner"))
    expect(await screen.findByText(/WhatsApp is not available on this platform/)).toBeInTheDocument()
    expect(screen.queryByLabelText("WhatsApp number for alerts")).not.toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Save WhatsApp numbers" })).not.toBeInTheDocument()
  })

  it("shows them when the platform has it on", async () => {
    install({ "GET /api/tenant/channels": [200, { channels: { bid_email: channel(), notify: channel(), whatsapp: channel({ platform_available: true }) } }] })
    render(<ChannelsTab />, as("owner"))
    expect(await screen.findByLabelText("WhatsApp number for alerts")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Save WhatsApp numbers" })).toBeInTheDocument()
  })
})
