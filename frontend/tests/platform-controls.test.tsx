import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { buildControlsChange } from "@/components/platform/controls-panel"
import type { PlatformControls } from "@/lib/platform-api"
import { setCsrfCookie, showPlatform, signedIn } from "./platform-fake"

const CONTROLS: PlatformControls = {
  kill_switch: false,
  daily_token_ceiling: 1000,
  daily_spend_ceiling_usd: 5,
  unattended_release_enabled: false,
  whatsapp_enabled: false,
  retention_days: 30,
  updated_at: "2026-03-01T10:00:00Z",
  updated_by: "ops@platform.test",
}

beforeEach(() => setCsrfCookie("csrf-abc"))
afterEach(() => {
  setCsrfCookie(null)
  window.location.hash = ""
  vi.unstubAllGlobals()
})

function show(extra = {}) {
  const server = signedIn({
    "GET /platform/controls": { status: 200, body: { controls: CONTROLS } },
    ...extra,
  })
  showPlatform("#/controls")
  return server
}

describe("buildControlsChange", () => {
  it("returns only what differs, with an integer for tokens and a number for dollars", () => {
    expect(buildControlsChange(CONTROLS, { tokens: "1000", spend: "5" }).change).toEqual({})
    expect(buildControlsChange(CONTROLS, { tokens: "500", spend: "5.00" }).change).toEqual({ daily_token_ceiling: 500 })
    const c = buildControlsChange(CONTROLS, { tokens: "1000", spend: "2.5" }).change
    expect(c).toEqual({ daily_spend_ceiling_usd: 2.5 })
    expect(typeof c.daily_spend_ceiling_usd).toBe("number")
  })

  it("rejects what is not a whole number or an amount, and a negative", () => {
    expect(buildControlsChange(CONTROLS, { tokens: "12.5", spend: "5" }).problem).toMatch(/whole number/)
    expect(buildControlsChange(CONTROLS, { tokens: "-3", spend: "5" }).problem).toMatch(/whole number/)
    expect(buildControlsChange(CONTROLS, { tokens: "1000", spend: "abc" }).problem).toMatch(/amount in dollars/)
    expect(buildControlsChange(CONTROLS, { tokens: "1000", spend: "-1" }).problem).toMatch(/amount in dollars/)
  })

  it("treats a server that sends the spend ceiling as a string like a number", () => {
    const c = { ...CONTROLS, daily_spend_ceiling_usd: "5.0000" }
    expect(buildControlsChange(c, { tokens: "1000", spend: "5" }).change).toEqual({})
  })
})

describe("platform controls screen", () => {
  it("says in words whether the kill switch is on, and what the ceilings do", async () => {
    show()
    expect(await screen.findByText("Kill switch off")).toBeInTheDocument()
    expect(screen.getByText(/overrides every business/)).toBeInTheDocument()
    expect(screen.getByText(/A ceiling of 0 means nothing may be spent/)).toBeInTheDocument()
    expect(screen.getByLabelText("Daily token ceiling")).toHaveValue("1000")
  })

  it("turns the kill switch on after one confirmation that says it halts every business, sending only that field", async () => {
    const server = show({
      "PUT /platform/controls": { status: 200, body: { controls: { ...CONTROLS, kill_switch: true, updated_at: "2026-03-02T10:00:00Z" } } },
    })
    await userEvent.click(await screen.findByRole("button", { name: "Turn kill switch on" }))
    const dialog = await screen.findByRole("alertdialog")
    expect(dialog).toHaveTextContent("halts every business")
    expect(server.to("PUT", "/platform/controls")).toHaveLength(0) // not before confirming
    await userEvent.click(within(dialog).getByRole("button", { name: "Apply change" }))
    await waitFor(() => expect(server.to("PUT", "/platform/controls")).toHaveLength(1))
    const put = server.to("PUT", "/platform/controls")[0]
    expect(put.body).toEqual({ kill_switch: true })
    expect(put.headers["X-CSRF-Token"]).toBe("csrf-abc")
    expect(await screen.findByText("Kill switch ON: every business is halted")).toBeInTheDocument()
  })

  it("sends only the ceiling that changed, as an integer", async () => {
    const server = show({
      "PUT /platform/controls": { status: 200, body: { controls: { ...CONTROLS, daily_token_ceiling: 500, updated_at: "2026-03-02T10:00:00Z" } } },
    })
    const tokens = await screen.findByLabelText("Daily token ceiling")
    await userEvent.clear(tokens)
    await userEvent.type(tokens, "500")
    await userEvent.click(screen.getByRole("button", { name: "Review and save ceilings" }))
    const dialog = await screen.findByRole("alertdialog")
    expect(dialog).toHaveTextContent(/lowered to 500 tokens/)
    await userEvent.click(within(dialog).getByRole("button", { name: "Apply change" }))
    await waitFor(() => expect(server.to("PUT", "/platform/controls")).toHaveLength(1))
    const body = server.to("PUT", "/platform/controls")[0].body as Record<string, unknown>
    expect(body).toEqual({ daily_token_ceiling: 500 })
    expect(Number.isInteger(body.daily_token_ceiling)).toBe(true)
    expect(await screen.findByText(/Saved\./)).toBeInTheDocument()
  })

  it("sends a spend ceiling of 0 as the number 0 and says it means nothing may be spent", async () => {
    const server = show({
      "PUT /platform/controls": { status: 200, body: { controls: { ...CONTROLS, daily_spend_ceiling_usd: 0, updated_at: "x" } } },
    })
    const spend = await screen.findByLabelText("Daily spend ceiling (USD)")
    await userEvent.clear(spend)
    await userEvent.type(spend, "0")
    await userEvent.click(screen.getByRole("button", { name: "Review and save ceilings" }))
    const dialog = await screen.findByRole("alertdialog")
    expect(dialog).toHaveTextContent("nothing may be spent")
    await userEvent.click(within(dialog).getByRole("button", { name: "Apply change" }))
    await waitFor(() => expect(server.to("PUT", "/platform/controls")).toHaveLength(1))
    const body = server.to("PUT", "/platform/controls")[0].body as Record<string, unknown>
    expect(body).toEqual({ daily_spend_ceiling_usd: 0 })
    expect(body.daily_spend_ceiling_usd).toBe(0)
  })

  it("sends nothing when nothing changed, or when a value is not a whole number", async () => {
    const server = show()
    await userEvent.click(await screen.findByRole("button", { name: "Review and save ceilings" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("Nothing changed")
    const tokens = screen.getByLabelText("Daily token ceiling")
    await userEvent.clear(tokens)
    await userEvent.type(tokens, "12.5")
    await userEvent.click(screen.getByRole("button", { name: "Review and save ceilings" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("whole number")
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument()
    expect(server.calls.filter((c) => c.method === "PUT")).toHaveLength(0)
  })

  it("shows the server's refusal inside the confirmation and leaves the controls as they were", async () => {
    show({ "PUT /platform/controls": { status: 422, body: { detail: [{ loc: ["body", "daily_token_ceiling"], msg: "Input should be a valid integer" }] } } })
    const tokens = await screen.findByLabelText("Daily token ceiling")
    await userEvent.clear(tokens)
    await userEvent.type(tokens, "5")
    await userEvent.click(screen.getByRole("button", { name: "Review and save ceilings" }))
    const dialog = await screen.findByRole("alertdialog")
    await userEvent.click(within(dialog).getByRole("button", { name: "Apply change" }))
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("daily_token_ceiling: Input should be a valid integer")
    expect(screen.getByText("Kill switch off")).toBeInTheDocument()
  })

  it("shows a load failure as an error, not as default controls", async () => {
    signedIn({ "GET /platform/controls": { status: 500, body: { detail: "controls unreadable" } } })
    showPlatform("#/controls")
    expect(await screen.findByRole("alert")).toHaveTextContent("controls unreadable")
    expect(screen.queryByText("Kill switch off")).not.toBeInTheDocument()
  })
})

describe("platform policy", () => {
  it("shows that every bid is released by a person, and that WhatsApp is off, by default", async () => {
    show()
    expect(await screen.findByText("Every bid is released by a person")).toBeInTheDocument()
    expect(screen.getByText("Email alerts only")).toBeInTheDocument()
    expect(screen.getByLabelText(/Days a closed business is kept/)).toHaveValue("30")
  })

  it("turns unattended release on only after a confirmation that says what it allows, sending only that field", async () => {
    const server = show({
      "PUT /platform/controls": { status: 200, body: { controls: { ...CONTROLS, unattended_release_enabled: true, updated_at: "x" } } },
    })
    await userEvent.click(await screen.findByRole("button", { name: "Turn unattended release on" }))
    const dialog = await screen.findByRole("alertdialog")
    expect(dialog).toHaveTextContent(/with no person releasing it/)
    expect(server.to("PUT", "/platform/controls")).toHaveLength(0)
    await userEvent.click(within(dialog).getByRole("button", { name: "Apply change" }))
    await waitFor(() => expect(server.to("PUT", "/platform/controls")).toHaveLength(1))
    expect(server.to("PUT", "/platform/controls")[0].body).toEqual({ unattended_release_enabled: true })
    expect(await screen.findByText("Unattended release ON")).toBeInTheDocument()
  })

  it("changes the retention period with a warning that closed businesses keep the date they were given", async () => {
    const server = show({
      "PUT /platform/controls": { status: 200, body: { controls: { ...CONTROLS, retention_days: 60, updated_at: "x" } } },
    })
    const days = await screen.findByLabelText(/Days a closed business is kept/)
    await userEvent.clear(days)
    await userEvent.type(days, "60")
    await userEvent.click(screen.getByRole("button", { name: "Review and save retention" }))
    const dialog = await screen.findByRole("alertdialog")
    expect(dialog).toHaveTextContent(/already closed keep the date they were given/)
    await userEvent.click(within(dialog).getByRole("button", { name: "Apply change" }))
    await waitFor(() => expect(server.to("PUT", "/platform/controls")).toHaveLength(1))
    expect(server.to("PUT", "/platform/controls")[0].body).toEqual({ retention_days: 60 })
  })

  it("refuses a retention that is not a whole number of days from 1 to 3650, sending nothing", async () => {
    const server = show()
    const days = await screen.findByLabelText(/Days a closed business is kept/)
    for (const bad of ["0", "3651", "7.5", "abc"]) {
      await userEvent.clear(days)
      await userEvent.type(days, bad)
      await userEvent.click(screen.getByRole("button", { name: "Review and save retention" }))
      expect(await screen.findByRole("alert")).toHaveTextContent("whole number of days")
    }
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument()
    expect(server.calls.filter((c) => c.method === "PUT")).toHaveLength(0)
  })
})
