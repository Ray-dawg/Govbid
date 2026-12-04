import { render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { ApprovalCard } from "@/components/approval-card"
import { CopilotPanel } from "@/components/copilot-panel"
import { ControlsTab } from "@/components/settings/controls-tab"
import { Sidebar } from "@/components/sidebar"
import { TopBar } from "@/components/top-bar"
import { KnowledgePage } from "@/components/pages/knowledge-page"
import { OverviewPage } from "@/components/pages/overview-page"
import { PricePanel } from "@/components/bid/shared-draft-price"
import { EscalationCard } from "@/components/pages/queue-page"
import { SettingsPage } from "@/components/pages/settings-page"
import { SystemProvider } from "@/lib/system"
import type { Approval, Controls, KbFact, KbRate, Role } from "@/lib/types"
import { fakeFetch, sessionWrapper, setCsrfCookie } from "./helpers"

// Roles. The server enforces them; these tests check the screens do not invite people to click what will be
// refused: a viewer reads and changes nothing, an approver works bids but owns nothing, an owner has everything.

let fx: ReturnType<typeof fakeFetch>
function install(routes: Parameters<typeof fakeFetch>[0]) {
  fx = fakeFetch(routes)
  vi.stubGlobal("fetch", vi.fn(fx.impl))
}
const as = (role: Role) => ({ wrapper: sessionWrapper(role) })
// what the system provider (top bar, settings) also asks for
const SYS = {
  "GET /api/approvals": [200, { approvals: [] }] as [number, unknown],
  "GET /api/escalations": [200, { escalations: [] }] as [number, unknown],
  "GET /api/notifications": [200, { notifications: [], unread: 0 }] as [number, unknown],
}
const sys = (ui: React.ReactElement) => <SystemProvider>{ui}</SystemProvider>

beforeEach(() => {
  setCsrfCookie("csrf-1")
  window.location.hash = ""
})
afterEach(() => vi.unstubAllGlobals())

const CONTROLS: Controls = {
  kill_switch: false,
  tenant_kill_switch: false,
  platform_kill_switch: false,
  tenant_suspended: false,
  dry_run: true,
  unattended_value_cap: 0,
  autonomous_channels: [],
  daily_token_budget: 1000,
  per_bid_token_budget: 500,
  daily_spend_budget_usd: 5,
  per_bid_spend_budget_usd: 1,
  updated_at: null,
  updated_by: null,
}
const controlsBody = (over: Partial<Controls> = {}) => [200, { controls: { ...CONTROLS, ...over }, usage_today: { tokens: 10, usd: 0.1, unpriced: false } }] as [number, unknown]

function approval(): Approval {
  return {
    id: "ap-1",
    rfp_id: "bid-1",
    checkpoint_type: "qualification",
    status: "pending",
    requested_by: "QualificationAgent",
    context: { QualificationAgent: { go_decision: true, score: 74, rationale: "Fits the scope." } },
    reviewer_notes: null,
    decided_by: null,
    decided_at: null,
    created_at: new Date().toISOString(),
    stage_from: "discovered",
    stage_to: "qualified",
    applied_at: null,
    apply_note: null,
    artifact_hash: "a".repeat(64),
    decided_artifact_hash: null,
  }
}

describe("approval card", () => {
  it("a viewer reads the card but has no Approve or Reject, and is told why", () => {
    render(<ApprovalCard approval={approval()} onDone={() => {}} />, as("viewer"))
    expect(screen.getByText("Model suggests: go")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Reject…" })).not.toBeInTheDocument()
    expect(screen.getByText(/Your role is viewer: you can read but not change anything/)).toBeInTheDocument()
  })

  it.each(["approver", "owner"] as const)("an %s can approve and reject", (role) => {
    render(<ApprovalCard approval={approval()} onDone={() => {}} />, as(role))
    expect(screen.getByRole("button", { name: "Approve" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Reject…" })).toBeInTheDocument()
  })
})

describe("settings: what each role sees", () => {
  const ownerTabs = ["Controls", "Setup", "Team", "Security", "Mailboxes and alerts", "Preferences", "Support access", "Export"]

  it("an owner sees every section", async () => {
    install({ ...SYS, "GET /api/controls": controlsBody() })
    render(sys(<SettingsPage />), as("owner"))
    const nav = await screen.findByRole("navigation", { name: "Settings sections" })
    expect(within(nav).getAllByRole("link").map((a) => a.textContent)).toEqual(ownerTabs)
  })

  it.each(["approver", "viewer"] as const)("a %s sees only the controls, setup, team and their own security, and not the owner-only sections", async (role) => {
    install({ ...SYS, "GET /api/controls": controlsBody() })
    render(sys(<SettingsPage />), as(role))
    const nav = await screen.findByRole("navigation", { name: "Settings sections" })
    expect(within(nav).getAllByRole("link").map((a) => a.textContent)).toEqual(["Controls", "Setup", "Team", "Security"])
  })

  it("an approver who types an owner-only address gets a refusal in words and no request for that data", async () => {
    window.location.hash = "#/settings?tab=channels"
    install({ ...SYS, "GET /api/controls": controlsBody() })
    render(sys(<SettingsPage />), as("approver"))
    expect(await screen.findByText(/Only an owner can do this\. Showing the controls instead/)).toBeInTheDocument()
    expect(fx.calls.some((c) => c.url.includes("/tenant/channels"))).toBe(false)
  })
})

describe("controls", () => {
  const all = () => [...screen.getAllByRole("button"), ...screen.queryAllByRole("checkbox")]

  it("an owner can change them; a change goes to PUT /controls with the CSRF header, for the business's own switch", async () => {
    install({
      "GET /api/controls": controlsBody(),
      "PUT /api/controls": [200, { controls: { ...CONTROLS, tenant_kill_switch: true, kill_switch: true } }],
      "GET /api/approvals": [200, { approvals: [] }],
      "GET /api/escalations": [200, { escalations: [] }],
      "GET /api/notifications": [200, { notifications: [], unread: 0 }],
    })
    render(
      <SystemProvider>
        <ControlsTab />
      </SystemProvider>,
      as("owner"),
    )
    expect(await screen.findByText("Your own kill switch is off")).toBeInTheDocument()
    await userEvent.click(screen.getByRole("button", { name: "STOP EVERYTHING (turn ON)" }))
    const dialog = await screen.findByRole("alertdialog")
    await userEvent.click(within(dialog).getByRole("button", { name: "Turn it on and stop everything" }))
    await waitFor(() => expect(fx.calls.some((c) => c.method === "PUT")).toBe(true))
    const put = fx.calls.find((c) => c.method === "PUT")!
    expect(put.body).toEqual({ kill_switch: true })
    expect(put.headers["X-CSRF-Token"]).toBe("csrf-1")
  })

  it.each(["approver", "viewer"] as const)("a %s sees them read-only: every button is off and it says why", async (role) => {
    install({ ...SYS, "GET /api/controls": controlsBody() })
    render(sys(<ControlsTab />), as(role))
    expect(await screen.findByText(/Only an owner can do this\. You can see the controls here but not change them\./)).toBeInTheDocument()
    const buttons = screen.getAllByRole("button")
    expect(buttons.length).toBeGreaterThan(3)
    for (const b of all()) expect(b).toBeDisabled()
  })

  it("when the platform operator halts work, it says so in words and that the business's own switch is separate", async () => {
    install({ ...SYS, "GET /api/controls": controlsBody({ kill_switch: true, platform_kill_switch: true }) })
    render(sys(<ControlsTab />), as("owner"))
    expect(await screen.findByText(/Halted by the platform operator/)).toBeInTheDocument()
    expect(screen.getByText(/Your own kill switch below is separate and is off/)).toBeInTheDocument()
    expect(screen.getByText("Your own kill switch is off")).toBeInTheDocument()
    expect(screen.getByText(/Work is still halted, but not by this switch/)).toBeInTheDocument()
    // the owner can still use their own switch
    expect(screen.getByRole("button", { name: "STOP EVERYTHING (turn ON)" })).toBeEnabled()
  })

  it("a suspension is named as such", async () => {
    install({ ...SYS, "GET /api/controls": controlsBody({ kill_switch: true, tenant_suspended: true }) })
    render(sys(<ControlsTab />), as("owner"))
    expect(await screen.findByText(/This business is suspended\. Nothing runs and nothing is sent/)).toBeInTheDocument()
  })
})

describe("overview", () => {
  const base = {
    "GET /api/analytics": [200, { total_bids: 0, active_bids: 0, by_stage: {}, by_department: {}, avg_tokens_per_run: 0, total_agent_runs: 0 }] as [number, unknown],
    "GET /api/tracking/deadlines": [200, { deadlines: [] }] as [number, unknown],
    "GET /api/notifications": [200, { notifications: [], unread: 0 }] as [number, unknown],
    "GET /api/approvals": [200, { approvals: [] }] as [number, unknown],
    "GET /api/escalations": [200, { escalations: [] }] as [number, unknown],
  }

  it("shows the setup checklist at the top while a required step is missing, and the platform halt in words", async () => {
    install({
      ...base,
      "GET /api/controls": controlsBody({ kill_switch: true, platform_kill_switch: true }),
      "GET /api/tenant/onboarding": [
        200,
        { ready_to_bid: false, items: [{ key: "rates", label: "Rate card", done: false, required: true, detail: "No verified rate yet", where: "#/knowledge" }] },
      ],
    })
    render(
      <SystemProvider>
        <OverviewPage />
      </SystemProvider>,
      as("owner"),
    )
    expect(await screen.findByText("Finish setting up this business")).toBeInTheDocument()
    expect(screen.getByText("No verified rate yet")).toBeInTheDocument()
    expect(await screen.findByText(/Halted by the platform operator/)).toBeInTheDocument()
    expect(screen.getByText(/This is not your own kill switch \(which is off\)/)).toBeInTheDocument()
  })
})

describe("top bar and sidebar", () => {
  it("show the business's name, and the person's role next to their email", async () => {
    install({
      "GET /api/controls": controlsBody(),
      "GET /api/approvals": [200, { approvals: [] }],
      "GET /api/escalations": [200, { escalations: [] }],
      "GET /api/notifications": [200, { notifications: [], unread: 0 }],
    })
    render(
      <SystemProvider>
        <TopBar page="overview" copilotOpen={false} onCopilotToggle={() => {}} theme="light" onTheme={() => {}} />
        <Sidebar expanded onToggle={() => {}} current="overview" />
      </SystemProvider>,
      as("approver"),
    )
    expect(screen.getAllByText("Acme Ltd").length).toBeGreaterThanOrEqual(2)
    expect(screen.getByText("approver@example.test")).toBeInTheDocument()
    expect(screen.getByText("approver")).toBeInTheDocument()
    expect(await screen.findByText("Dry-run")).toBeInTheDocument()
  })

  it("says HALTED by platform, or SUSPENDED, in the bar", async () => {
    install({
      "GET /api/controls": controlsBody({ kill_switch: true, platform_kill_switch: true }),
      "GET /api/approvals": [200, { approvals: [] }],
      "GET /api/escalations": [200, { escalations: [] }],
      "GET /api/notifications": [200, { notifications: [], unread: 0 }],
    })
    render(
      <SystemProvider>
        <TopBar page="overview" copilotOpen={false} onCopilotToggle={() => {}} theme="light" onTheme={() => {}} />
      </SystemProvider>,
      as("owner"),
    )
    expect(await screen.findByText("HALTED by platform")).toBeInTheDocument()
  })
})

describe("company facts", () => {
  const fact = (over: Partial<KbFact>): KbFact => ({
    id: "f1",
    kind: "capability",
    key: null,
    title: "ISO 9001 certified",
    statement: "We are certified.",
    data: {},
    source: null,
    verified: false,
    verified_by: null,
    verified_at: null,
    expires_at: null,
    active: true,
    created_by: "x",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...over,
  })
  const routes = {
    "GET /api/kb/facts": [200, { facts: [fact({})] }] as [number, unknown],
    "GET /api/kb/rates": [200, { rates: [] as KbRate[] }] as [number, unknown],
  }

  it("only an owner can verify or retire; an approver can still edit and add", async () => {
    install(routes)
    render(<KnowledgePage />, as("approver"))
    expect(await screen.findByRole("button", { name: /^Verify/ })).toBeDisabled()
    expect(screen.getByRole("button", { name: /^Retire/ })).toBeDisabled()
    expect(screen.getByRole("button", { name: /^Edit/ })).toBeEnabled()
    expect(screen.getByRole("button", { name: "Add a fact" })).toBeEnabled()
  })

  it("an owner can verify and retire", async () => {
    install(routes)
    render(<KnowledgePage />, as("owner"))
    expect(await screen.findByRole("button", { name: /^Verify/ })).toBeEnabled()
    expect(screen.getByRole("button", { name: /^Retire/ })).toBeEnabled()
  })

  it("a viewer can change nothing here", async () => {
    install(routes)
    render(<KnowledgePage />, as("viewer"))
    expect(await screen.findByRole("button", { name: /^Verify/ })).toBeDisabled()
    expect(screen.getByRole("button", { name: /^Edit/ })).toBeDisabled()
    expect(screen.getByRole("button", { name: "Add a fact" })).toBeDisabled()
  })
})

describe("copilot", () => {
  it("a viewer cannot send (the chat is a write); an approver can", async () => {
    install({ "GET /api/opportunities": [200, { opportunities: [], total: 0 }] })
    const { unmount } = render(<CopilotPanel open onClose={() => {}} />, as("viewer"))
    expect(screen.getByLabelText("Your question for the copilot")).toBeDisabled()
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled()
    unmount()
    render(<CopilotPanel open onClose={() => {}} />, as("approver"))
    expect(screen.getByLabelText("Your question for the copilot")).toBeEnabled()
  })
})

describe("changes inside a bid", () => {
  it("a viewer cannot open the price form, an approver can", async () => {
    install({ "GET /api/bids/bid-1/price": [200, { price: null }] })
    const { unmount } = render(<PricePanel bidId="bid-1" onChanged={() => {}} />, as("viewer"))
    const set = await screen.findByRole("button", { name: "Set the price" })
    expect(set).toBeDisabled()
    expect(set).toHaveAttribute("title", "Your role is viewer: you can read but not change anything.")
    unmount()
    render(<PricePanel bidId="bid-1" onChanged={() => {}} />, as("approver"))
    expect(await screen.findByRole("button", { name: "Set the price" })).toBeEnabled()
  })

  it("a viewer cannot deal with an escalation, an approver can", () => {
    const item = { id: "e1", rfp_id: "bid-1", kind: "needs_input", reason: "x", raised_by: "agent", created_at: new Date().toISOString(), resolved_at: null, resolved_by: null, resolution: null, title: "T", solicitation_number: null }
    const { unmount } = render(<EscalationCard item={item as never} onDone={() => {}} />, as("viewer"))
    expect(screen.getByRole("button", { name: "Deal with it…" })).toBeDisabled()
    unmount()
    render(<EscalationCard item={item as never} onDone={() => {}} />, as("approver"))
    expect(screen.getByRole("button", { name: "Deal with it…" })).toBeEnabled()
  })
})
