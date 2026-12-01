import { render as baseRender, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { ApprovalCard } from "@/components/approval-card"
import type { Approval } from "@/lib/types"
import { sessionWrapper } from "./helpers"

// The card reads who is signed in (an approver or owner may decide). These tests are about the card, so they sign in as an approver.
const render = (ui: React.ReactElement) => baseRender(ui, { wrapper: sessionWrapper("approver") })

// Defects found by an independent review of the approval card, each pinned so it cannot come back.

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
    artifact_hash: "a".repeat(64),
    decided_artifact_hash: null,
    ...over,
  }
}

function finalApproval(mode: string): Approval {
  return approval({
    checkpoint_type: "submission",
    stage_from: "ready",
    stage_to: "submitted",
    context: {
      submission: {
        mode,
        channel: "email",
        destination: "bids@dept.gc.ca",
        bid_value: 1000,
        files: [],
        email: { subject: "Bid", body: "Body" },
        reasons: [],
      },
    },
  })
}

const fetchMock = vi.fn()
const respond = (status: number, body: unknown) =>
  fetchMock.mockImplementation(() => Promise.resolve(new Response(JSON.stringify(body), { status })))

beforeEach(() => {
  fetchMock.mockReset()
  vi.stubGlobal("fetch", fetchMock)
})
afterEach(() => vi.unstubAllGlobals())

describe("ApprovalCard: review findings", () => {
  it("a new version of the same approval is a NEW card: the read tick does not carry over", async () => {
    respond(200, {})
    const first = approval()
    const { rerender } = render(<ApprovalCard approval={first} onDone={() => {}} />)
    await userEvent.click(screen.getByRole("checkbox"))
    expect(screen.getByRole("button", { name: "Approve" })).toBeEnabled()
    // the same pending approval is refreshed in place (same id) with a different artifact hash
    rerender(<ApprovalCard approval={{ ...first, artifact_hash: "c".repeat(64) }} onDone={() => {}} />)
    expect(screen.getByRole("checkbox")).not.toBeChecked()
    expect(screen.getByRole("button", { name: "Approve" })).toBeDisabled()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("after a decision is recorded the card does nothing more, so a second click cannot be reported as a refusal", async () => {
    respond(200, {})
    render(<ApprovalCard approval={approval()} onDone={() => {}} />)
    await userEvent.click(screen.getByRole("checkbox"))
    await userEvent.click(screen.getByRole("button", { name: "Approve" }))
    await screen.findByText(/Your decision was recorded/)
    expect(screen.getByRole("button", { name: "Approve" })).toBeDisabled()
    expect(screen.getByRole("button", { name: "Reject…" })).toBeDisabled()
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it("a refusal shows the server's own reason and does not claim to know what changed", async () => {
    respond(409, { detail: "approval is not pending" })
    render(<ApprovalCard approval={approval()} onDone={() => {}} />)
    await userEvent.click(screen.getByRole("checkbox"))
    await userEvent.click(screen.getByRole("button", { name: "Approve" }))
    expect(await screen.findByText(/approval is not pending/)).toBeInTheDocument()
  })

  it("a final approval with no package details cannot be approved from the card", async () => {
    const a = approval({ checkpoint_type: "submission", stage_from: "ready", stage_to: "submitted", context: {} })
    render(<ApprovalCard approval={a} onDone={() => {}} />)
    expect(screen.getByText(/No package details were recorded/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole("checkbox"))
    expect(screen.getByRole("button", { name: "Approve" })).toBeDisabled()
  })

  it("anything that is not positively a rehearsal is treated as a real send, with the confirmation", async () => {
    respond(200, {})
    render(<ApprovalCard approval={finalApproval("something_new")} onDone={() => {}} />)
    await userEvent.click(screen.getByRole("checkbox"))
    await userEvent.click(screen.getByRole("button", { name: "Approve" }))
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("a compliance check that checked nothing is not shown as a pass", () => {
    const a = approval({
      checkpoint_type: "compliance",
      stage_from: "drafting",
      stage_to: "review",
      context: { ComplianceAgent: { mandatory_met: 0, mandatory_total: 0, summary: "none" } },
    })
    render(<ApprovalCard approval={a} onDone={() => {}} />)
    expect(screen.getByText("No mandatory requirements were checked")).toBeInTheDocument()
    expect(screen.queryByText(/mandatory requirements met/)).not.toBeInTheDocument()
  })

  it("a reject note that was typed and then cancelled is not saved as the approval note", async () => {
    respond(200, {})
    render(<ApprovalCard approval={approval()} onDone={() => {}} />)
    await userEvent.click(screen.getByRole("button", { name: "Reject…" }))
    await userEvent.type(screen.getByLabelText(/What needs to change/), "too expensive")
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }))
    await userEvent.click(screen.getByRole("checkbox"))
    await userEvent.click(screen.getByRole("button", { name: "Approve" }))
    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    expect(JSON.parse(fetchMock.mock.calls[0][1].body).notes).toBeNull()
  })
})
