import { render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { SectionPanel } from "@/components/bid/shared-draft-section"
import type { Section } from "@/lib/types"
import { fakeFetch, sessionWrapper, setCsrfCookie } from "./helpers"

// A save of a draft section says which version it was written against, and the server refuses it when the
// section has moved on. These tests drive the editor as a person would.

let fx: ReturnType<typeof fakeFetch>
function install(routes: Parameters<typeof fakeFetch>[0]) {
  fx = fakeFetch(routes)
  vi.stubGlobal("fetch", vi.fn(fx.impl))
}
beforeEach(() => setCsrfCookie("csrf-1"))
afterEach(() => vi.unstubAllGlobals())

const section = (over: Partial<Section> = {}): Section => ({
  section_number: "4.1",
  title: "Approach",
  content: "Our approach.",
  status: "draft",
  agent_id: "writer",
  version: 3,
  word_count: 2,
  fact_ids: [],
  issues: [],
  blocking: false,
  updated_at: "2026-03-01T10:00:00Z",
  ...over,
})

const props = { bidId: "bid-1", onSaved: () => {}, onDirtyChange: () => {}, onCancelNew: () => {} }
const as = { wrapper: sessionWrapper("approver") }

async function edit(text: string) {
  await userEvent.click(await screen.findByRole("button", { name: "Edit this section" }))
  const box = await screen.findByLabelText("Text of the section")
  await userEvent.clear(box)
  await userEvent.type(box, text)
}

describe("saving a section", () => {
  it("sends the version the person opened, and nothing else about versions", async () => {
    install({
      "PUT /api/bids/bid-1/sections/4.1": [200, { section: "4.1", version: 4, status: "draft", issues: [] }],
      "GET /api/kb/facts": [200, { facts: [] }],
    })
    render(<SectionPanel {...props} section={section()} />, as)
    await edit("My careful rewrite.")
    await userEvent.click(screen.getByRole("button", { name: "Save section" }))
    await waitFor(() => expect(fx.calls.some((c) => c.method === "PUT")).toBe(true))
    const put = fx.calls.find((c) => c.method === "PUT")!
    expect(put.body).toMatchObject({ content: "My careful rewrite.", status: "draft", expected_version: 3 })
    expect(put.headers["X-CSRF-Token"]).toBe("csrf-1")
  })

  it("a new section is saved as version 0, so it can never replace one that appeared meanwhile", async () => {
    install({
      "PUT /api/bids/bid-1/sections/9": [200, { section: "9", version: 1, status: "draft", issues: [] }],
      "GET /api/kb/facts": [200, { facts: [] }],
    })
    render(<SectionPanel {...props} section={null} existingNumbers={["4.1"]} />, as)
    await userEvent.type(await screen.findByLabelText(/Section number/), "9")
    await userEvent.type(screen.getByLabelText("Text of the section"), "A brand new section.")
    await userEvent.click(screen.getByRole("button", { name: "Save section" }))
    await waitFor(() => expect(fx.calls.some((c) => c.method === "PUT")).toBe(true))
    expect(fx.calls.find((c) => c.method === "PUT")!.body).toMatchObject({ expected_version: 0 })
  })

  it("a refused stale save shows the server's words and keeps what was typed", async () => {
    const detail = "Section 4.1 changed since you opened it (it is now at version 4, you were editing version 3). Reload it, then make your change again."
    install({
      "PUT /api/bids/bid-1/sections/4.1": [409, { detail }],
      "GET /api/kb/facts": [200, { facts: [] }],
    })
    render(<SectionPanel {...props} section={section()} />, as)
    await edit("Text that must not be lost.")
    await userEvent.click(screen.getByRole("button", { name: "Save section" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("changed since you opened it")
    expect(screen.getByLabelText("Text of the section")).toHaveValue("Text that must not be lost.")
    expect(screen.getByText(/nothing you typed was lost/i)).toBeInTheDocument()
  })

  it("when a newer version arrives mid-edit, offers a choice, and saves against the newer version only after one is made", async () => {
    install({
      "PUT /api/bids/bid-1/sections/4.1": [200, { section: "4.1", version: 6, status: "draft", issues: [] }],
      "GET /api/kb/facts": [200, { facts: [] }],
    })
    const { rerender } = render(<SectionPanel {...props} section={section()} />, as)
    await edit("Mine.")
    rerender(<SectionPanel {...props} section={section({ version: 5, content: "A background job's text." })} />)
    expect(await screen.findByText(/would be refused/)).toBeInTheDocument()
    expect(screen.getByLabelText("Text of the section")).toHaveValue("Mine.") // never silently replaced
    await userEvent.click(screen.getByRole("button", { name: "Keep mine and replace the newer text" }))
    await userEvent.click(screen.getByRole("button", { name: "Save section" }))
    await waitFor(() => expect(fx.calls.some((c) => c.method === "PUT")).toBe(true))
    expect(fx.calls.find((c) => c.method === "PUT")!.body).toMatchObject({ content: "Mine.", expected_version: 5 })
  })

  it("'take the newer text' replaces the box with it and saves against that version", async () => {
    install({ "GET /api/kb/facts": [200, { facts: [] }] })
    const { rerender } = render(<SectionPanel {...props} section={section()} />, as)
    await edit("Mine.")
    rerender(<SectionPanel {...props} section={section({ version: 5, content: "A background job's text." })} />)
    await userEvent.click(await screen.findByRole("button", { name: "Take the newer text (drops mine)" }))
    expect(screen.getByLabelText("Text of the section")).toHaveValue("A background job's text.")
  })
})
