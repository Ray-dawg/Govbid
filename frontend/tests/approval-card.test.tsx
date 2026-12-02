import { render as baseRender, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { ApprovalCard } from "@/components/approval-card"
import type { Approval } from "@/lib/types"
import { releaserWrapper, sessionWrapper } from "./helpers"

// The card reads who is signed in (an approver or owner may decide). These tests are about the card, so they sign in as an approver who may release (the final send gate needs that).
const render = (ui: React.ReactElement) => baseRender(ui, { wrapper: releaserWrapper() })

// The approval card is where a person's decision is bound to an exact artifact version. These tests drive it as
// a person would and check what it will, and will NOT, send to the server.

const HASH = "a".repeat(64)

function approval(over: Partial<Approval> = {}): Approval {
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
    artifact_hash: HASH,
    decided_artifact_hash: null,
    ...over,
  }
}

function submission(mode: "dry_run" | "live"): Approval {
  return approval({
    checkpoint_type: "submission",
    stage_from: "ready",
    stage_to: "submitted",
    context: {
      submission: {
        mode,
        channel: "email",
        destination: "bids@dept.gc.ca",
        bid_value: 130000,
        files: [{ name: "BID_proposal.pdf", role: "proposal", bytes: 1000, pages: 2, sha256: "b".repeat(64) }],
        email: { subject: "Bid - X", body: "Please find attached." },
        reasons: [],
      },
    },
  })
}

const fetchMock = vi.fn()
function respond(status: number, body: unknown) {
  fetchMock.mockImplementation(() => Promise.resolve(new Response(JSON.stringify(body), { status })))
}

beforeEach(() => {
  fetchMock.mockReset()
  vi.stubGlobal("fetch", fetchMock)
})
afterEach(() => vi.unstubAllGlobals())

describe("ApprovalCard", () => {
  it("cannot approve until the person says they read it", async () => {
    respond(200, {})
    render(<ApprovalCard approval={approval()} onDone={() => {}} />)
    const approve = screen.getByRole("button", { name: "Approve" })
    expect(approve).toBeDisabled()
    await userEvent.click(screen.getByRole("checkbox"))
    expect(approve).toBeEnabled()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("approves exactly the version it showed: the artifact hash goes with the decision", async () => {
    respond(200, { status: "approved" })
    const onDone = vi.fn()
    render(<ApprovalCard approval={approval()} onDone={onDone} />)
    await userEvent.click(screen.getByRole("checkbox"))
    await userEvent.type(screen.getByLabelText("Optional note"), "looks right")
    await userEvent.click(screen.getByRole("button", { name: "Approve" }))
    await waitFor(() => expect(onDone).toHaveBeenCalledTimes(1))
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe("/api/approvals/ap-1/approve")
    expect(JSON.parse(init.body)).toEqual({ artifact_hash: HASH, notes: "looks right" })
  })

  it("rejecting needs feedback, and the feedback goes back with the rejection", async () => {
    respond(200, {})
    const onDone = vi.fn()
    render(<ApprovalCard approval={approval()} onDone={onDone} />)
    await userEvent.click(screen.getByRole("button", { name: "Reject…" }))
    const send = screen.getByRole("button", { name: "Reject with feedback" })
    expect(send).toBeDisabled() // no feedback, no rejection
    await userEvent.type(screen.getByLabelText(/What needs to change/), "price is wrong")
    await userEvent.click(send)
    await waitFor(() => expect(onDone).toHaveBeenCalled())
    expect(fetchMock.mock.calls[0][0]).toBe("/api/approvals/ap-1/reject")
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ notes: "price is wrong" })
  })

  it("a stale approval is refused by the server, shown verbatim, and the card asks to be reloaded", async () => {
    respond(409, { detail: "The artifact changed since you looked at it" })
    const onDone = vi.fn()
    render(<ApprovalCard approval={approval()} onDone={onDone} />)
    await userEvent.click(screen.getByRole("checkbox"))
    await userEvent.click(screen.getByRole("button", { name: "Approve" }))
    expect(await screen.findByText(/The server refused this approval: The artifact changed since you looked at it/)).toBeInTheDocument()
    expect(onDone).toHaveBeenCalledTimes(1) // the parent reloads, so the current version is what is shown next
  })

  it("any other refusal is shown in the server's words and does NOT reload as if it had worked", async () => {
    respond(503, { detail: "kill switch is engaged; autonomous work is halted" })
    const onDone = vi.fn()
    render(<ApprovalCard approval={approval()} onDone={onDone} />)
    await userEvent.click(screen.getByRole("checkbox"))
    await userEvent.click(screen.getByRole("button", { name: "Approve" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("kill switch is engaged")
    expect(onDone).not.toHaveBeenCalled()
  })

  it("labels the model's recommendation as a recommendation, never as the decision", () => {
    render(<ApprovalCard approval={approval()} onDone={() => {}} />)
    expect(screen.getByText("Model suggests: go")).toBeInTheDocument()
    expect(screen.getByText(/A recommendation only/)).toBeInTheDocument()
  })

  it("shows the hash the decision is bound to", () => {
    render(<ApprovalCard approval={approval()} onDone={() => {}} />)
    expect(screen.getByText(/Decision is bound to version/)).toBeInTheDocument()
    expect(screen.getByTitle(HASH)).toBeInTheDocument()
  })
})

describe("ApprovalCard: the final approval to send", () => {
  it("in dry-run, says it is a rehearsal and sends nothing extra to confirm", async () => {
    respond(200, {})
    render(<ApprovalCard approval={submission("dry_run")} onDone={() => {}} />)
    expect(screen.getByText(/Dry-run is on\./)).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Approve rehearsal" })).toBeDisabled()
    await userEvent.click(screen.getByRole("checkbox"))
    await userEvent.click(screen.getByRole("button", { name: "Approve rehearsal" }))
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1))
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument()
  })

  it("when live, nothing is sent until the person confirms in a dialog that names the address", async () => {
    respond(200, {})
    render(<ApprovalCard approval={submission("live")} onDone={() => {}} />)
    expect(screen.getByText(/Dry-run is off\./)).toBeInTheDocument()
    await userEvent.click(screen.getByRole("checkbox"))
    await userEvent.click(screen.getByRole("button", { name: "Approve" }))
    const dialog = await screen.findByRole("alertdialog")
    expect(within(dialog).getByText("bids@dept.gc.ca")).toBeInTheDocument()
    expect(within(dialog).getByText(/cannot be taken back/)).toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled() // opening the dialog sent nothing
    await userEvent.click(within(dialog).getByRole("button", { name: "Not yet" }))
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("shows the exact email and the files that would go", () => {
    render(<ApprovalCard approval={submission("live")} onDone={() => {}} />)
    expect(screen.getByText("Please find attached.")).toBeInTheDocument()
    expect(screen.getByText("BID_proposal.pdf")).toBeInTheDocument()
    expect(screen.getByText("bids@dept.gc.ca")).toBeInTheDocument()
  })
})

// Who may open the final send gate: the owner, or an approver the owner named. Anyone who can decide may still reject.
describe("ApprovalCard: who may release", () => {
  const plain = (ui: React.ReactElement) => baseRender(ui, { wrapper: sessionWrapper("approver") })

  beforeEach(() => {
    fetchMock.mockReset()
    vi.stubGlobal("fetch", fetchMock)
  })
  afterEach(() => vi.unstubAllGlobals())

  it("an approver without the release permission cannot approve the final send, and is told why", async () => {
    plain(<ApprovalCard approval={submission("live")} onDone={() => {}} />)
    expect(screen.getByText(/needs the owner, or a person the owner has given the release permission/i)).toBeInTheDocument()
    await userEvent.click(screen.getByRole("checkbox"))
    expect(screen.getByRole("button", { name: "Approve" })).toBeDisabled()
    expect(screen.getByRole("button", { name: /^reject/i })).toBeEnabled() // turning a bid down is always open to an approver
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("the earlier gates are still open to any approver", () => {
    plain(<ApprovalCard approval={approval()} onDone={() => {}} />)
    expect(screen.queryByText(/release permission/i)).not.toBeInTheDocument()
  })

  it("an owner can release without being named", async () => {
    baseRender(<ApprovalCard approval={submission("live")} onDone={() => {}} />, {
      wrapper: sessionWrapper("owner"),
    })
    await userEvent.click(screen.getByRole("checkbox"))
    expect(screen.getByRole("button", { name: "Approve" })).toBeEnabled()
  })
})
