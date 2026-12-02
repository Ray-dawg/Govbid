import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { setCsrfCookie, showPlatform, signedIn } from "./platform-fake"

beforeEach(() => setCsrfCookie("csrf-abc"))
afterEach(() => {
  setCsrfCookie(null)
  window.location.hash = ""
  vi.unstubAllGlobals()
})

describe("usage", () => {
  const usage = (since: string) => ({
    status: 200,
    body: {
      since,
      usage: [
        { tenant_id: "t-1", calls: 12, input_tokens: 3400, output_tokens: 900, cost_usd: 0.4321, unpriced: false },
        { tenant_id: "t-2", calls: 3, input_tokens: 100, output_tokens: 50, cost_usd: 0, unpriced: true },
      ],
    },
  })

  it("joins business names, and says 'price unknown' instead of a cost when a call could not be priced", async () => {
    const server = signedIn({ "GET /platform/usage": (c) => usage(`2026-03-0${c.query.get("days") === "1" ? 1 : 2}T00:00:00Z`) })
    showPlatform("#/usage")
    const acme = (await screen.findByText("Acme Ltd")).closest("tr")!
    expect(acme).toHaveTextContent("3,400")
    expect(acme).toHaveTextContent("$0.4321")
    const birch = screen.getByText("Birch Inc").closest("tr")!
    expect(birch).toHaveTextContent("price unknown")
    expect(birch).not.toHaveTextContent("$0.00")
    expect(server.to("GET", "/platform/usage")[0].query.get("days")).toBe("1")
  })

  it("asks again with the chosen period (day, week, month)", async () => {
    const server = signedIn({ "GET /platform/usage": usage("2026-03-01T00:00:00Z") })
    showPlatform("#/usage")
    await screen.findByText("Acme Ltd")
    await userEvent.selectOptions(screen.getByLabelText("Period"), "Last 7 days")
    await waitFor(() => expect(server.to("GET", "/platform/usage").map((c) => c.query.get("days"))).toEqual(["1", "7"]))
    await userEvent.selectOptions(screen.getByLabelText("Period"), "Last 30 days")
    await waitFor(() => expect(server.to("GET", "/platform/usage").map((c) => c.query.get("days"))).toEqual(["1", "7", "30"]))
  })

  it("shows ids, with a note, when the business names cannot be loaded", async () => {
    signedIn({
      "GET /platform/tenants": { status: 500, body: { detail: "names unavailable" } },
      "GET /platform/usage": usage("2026-03-01T00:00:00Z"),
    })
    showPlatform("#/usage")
    expect(await screen.findByText(/Unknown business \(t-1\)/)).toBeInTheDocument()
    expect(screen.getByText(/Business names could not be loaded/)).toHaveTextContent("names unavailable")
  })
})

describe("health", () => {
  it("says 'Audit chain intact' or 'AUDIT CHAIN BROKEN' in words, broken first", async () => {
    signedIn({
      "GET /platform/health": {
        status: 200,
        body: {
          tenants: [
            { tenant_id: "t-1", bids: 4, queued_jobs: 1, running_jobs: 0, failed_jobs: 2, open_escalations: 3, users: 5, audit_chain_intact: true },
            { tenant_id: "t-2", bids: 0, queued_jobs: 0, running_jobs: 0, failed_jobs: 0, open_escalations: 0, users: 1, audit_chain_intact: false },
          ],
        },
      },
    })
    showPlatform("#/health")
    await screen.findByText("Acme Ltd")
    const rows = screen.getAllByRole("row").slice(1)
    expect(rows[0]).toHaveTextContent("Birch Inc")
    expect(rows[0]).toHaveTextContent("AUDIT CHAIN BROKEN")
    expect(rows[1]).toHaveTextContent("Acme Ltd")
    expect(rows[1]).toHaveTextContent("Audit chain intact")
    expect(rows[1]).toHaveTextContent("3") // open escalations are counts, shown plainly
  })
})

describe("overlaps", () => {
  it("names the businesses, explains the policy, and says nothing is shared with either business", async () => {
    signedIn({
      "GET /platform/overlaps": { status: 200, body: { overlaps: [{ solicitation_key: "PW-26-0001", tenant_ids: ["t-1", "t-2"], bids: 2 }] } },
    })
    showPlatform("#/overlaps")
    const row = (await screen.findByText("PW-26-0001")).closest("tr")!
    expect(row).toHaveTextContent("Acme Ltd, Birch Inc")
    expect(screen.getByText(/excluded from unattended release/)).toHaveTextContent("A person at each business releases their own")
    expect(screen.getByText(/excluded from unattended release/)).toHaveTextContent("Neither business is told about the other")
  })

  it("says plainly when there are none", async () => {
    signedIn({ "GET /platform/overlaps": { status: 200, body: { overlaps: [] } } })
    showPlatform("#/overlaps")
    expect(await screen.findByText("No overlaps")).toBeInTheDocument()
  })
})

describe("audit", () => {
  const events = [
    { seq: 9, occurred_at: "2026-03-01T10:00:00Z", event_type: "tenant.suspended", actor: "ops@platform.test", tenant_id: "t-2", subject: "t-2", detail: { reason: "unpaid" }, row_hash: "f".repeat(64) },
    { seq: 8, occurred_at: "2026-03-01T09:00:00Z", event_type: "platform.login", actor: "ops@platform.test", tenant_id: null, subject: null, detail: {}, row_hash: "e".repeat(64) },
  ]

  it("lists entries with business names, and filters by business", async () => {
    const server = signedIn({ "GET /platform/audit": { status: 200, body: { events, count: 2 } } })
    showPlatform("#/audit")
    expect(await screen.findByText("tenant.suspended")).toBeInTheDocument()
    expect(screen.getByRole("row", { name: /tenant\.suspended/ })).toHaveTextContent("Birch Inc")
    await userEvent.selectOptions(screen.getByLabelText("Business"), "Acme Ltd")
    await waitFor(() => expect(server.to("GET", "/platform/audit").at(-1)!.query.get("tenant_id")).toBe("t-1"))
    expect(server.to("GET", "/platform/audit")[0].query.get("limit")).toBe("50")
  })

  it("verifies the chain: intact in words", async () => {
    const server = signedIn({
      "GET /platform/audit": { status: 200, body: { events, count: 2 } },
      "GET /platform/audit/verify": { status: 200, body: { intact: true, problems: [] } },
    })
    showPlatform("#/audit")
    await userEvent.click(await screen.findByRole("button", { name: "Verify audit chain" }))
    expect(await screen.findByText("Audit chain intact")).toBeInTheDocument()
    expect(server.to("GET", "/platform/audit/verify")[0].headers).not.toHaveProperty("X-CSRF-Token")
  })

  it("verifies the chain: broken, with the entry and the reason", async () => {
    signedIn({
      "GET /platform/audit": { status: 200, body: { events, count: 2 } },
      "GET /platform/audit/verify": { status: 200, body: { intact: false, problems: [{ bad_seq: 8, reason: "hash does not match the previous entry" }] } },
    })
    showPlatform("#/audit")
    await userEvent.click(await screen.findByRole("button", { name: "Verify audit chain" }))
    const status = await screen.findByText("AUDIT CHAIN BROKEN")
    expect(status).toBeInTheDocument()
    expect(screen.getByText(/Entry 8: hash does not match the previous entry/)).toBeInTheDocument()
  })

  it("shows a failed load as an error, not as an empty log", async () => {
    signedIn({ "GET /platform/audit": { status: 500, body: { detail: "audit read failed" } } })
    showPlatform("#/audit")
    expect(await screen.findByRole("alert")).toHaveTextContent("audit read failed")
    expect(screen.queryByText("No audit entries match")).not.toBeInTheDocument()
  })
})

describe("ingestion", () => {
  it("starts a feed with a CSRF-protected POST and says it started", async () => {
    const server = signedIn({
      "GET /platform/ingestion/runs": { status: 200, body: { runs: [{ id: "r-1", feed: "open", status: "succeeded", rows: 120 }] } },
      "POST /platform/ingestion/runs": { status: 202, body: { started: true, feed: "open" } },
    })
    showPlatform("#/ingestion")
    expect(await screen.findByText("succeeded")).toBeInTheDocument()
    await userEvent.click(screen.getByRole("button", { name: "Load all open tenders" }))
    expect(await screen.findByText(/Started the “open” feed/)).toBeInTheDocument()
    const post = server.to("POST", "/platform/ingestion/runs")[0]
    expect(post.body).toEqual({ feed: "open" })
    expect(post.headers["X-CSRF-Token"]).toBe("csrf-abc")
  })

  it("shows the server's 409 when a run is already going", async () => {
    signedIn({
      "GET /platform/ingestion/runs": { status: 200, body: { runs: [] } },
      "POST /platform/ingestion/runs": { status: 409, body: { detail: "An ingestion run is already in progress" } },
    })
    showPlatform("#/ingestion")
    await userEvent.click(await screen.findByRole("button", { name: "Load new tenders" }))
    const alert = await screen.findByRole("alert")
    expect(alert).toHaveTextContent("An ingestion run is already in progress")
    expect(within(document.body).queryByText(/Started the/)).not.toBeInTheDocument()
  })
})


describe("usage: the billing report", () => {
  it("offers a CSV for a fixed period, and refuses a period that cannot be billed from", async () => {
    signedIn({ "GET /platform/usage": { status: 200, body: { since: "2026-03-01T00:00:00Z", usage: [] } } })
    showPlatform("#/usage")
    const from = await screen.findByLabelText("From (included)")
    const until = screen.getByLabelText("Until (not included)")
    await userEvent.clear(from)
    await userEvent.type(from, "2026-03-01")
    await userEvent.clear(until)
    await userEvent.type(until, "2026-04-01")
    const link = screen.getByRole("link", { name: "Download CSV" })
    expect(link).toHaveAttribute("href", "/api/platform/metering?start=2026-03-01&end=2026-04-01&format=csv")
    await userEvent.clear(until)
    await userEvent.type(until, "2026-02-01")
    expect(screen.queryByRole("link", { name: "Download CSV" })).not.toBeInTheDocument()
    expect(screen.getByRole("alert")).toHaveTextContent("must end after it starts")
    await userEvent.clear(until)
    await userEvent.type(until, "next month")
    expect(screen.getByRole("alert")).toHaveTextContent("YYYY-MM-DD")
  })

  it("starts on the previous calendar month", async () => {
    const { previousMonth } = await import("@/components/platform/usage-panel")
    expect(previousMonth(new Date("2026-04-15T12:00:00Z"))).toEqual({ start: "2026-03-01", end: "2026-04-01" })
    expect(previousMonth(new Date("2026-01-02T00:00:00Z"))).toEqual({ start: "2025-12-01", end: "2026-01-01" })
  })
})
