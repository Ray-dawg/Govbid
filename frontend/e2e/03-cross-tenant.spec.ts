import { expect, test } from "@playwright/test"
import { OTHER_MARKER, OTHER_OWNER, OWNER, apiAs, signedInPage } from "./helpers"

// One business must never be able to see, guess, or change another's data. These are the attempts a person (or a
// script run by one) could make from a signed-in browser or a bearer token, against the real database.

test("each business sees only its own bids, in the page", async ({ browser }) => {
  const a = await signedInPage(browser, OWNER)
  await a.page.goto("/#/pipeline")
  await expect(a.page.getByText(/\[DEMO\]/).first()).toBeVisible()
  expect(await a.page.content()).not.toContain(OTHER_MARKER)
  const b = await signedInPage(browser, OTHER_OWNER)
  await b.page.goto("/#/pipeline")
  await expect(b.page.getByText(OTHER_MARKER).first()).toBeVisible()
  expect(await b.page.content()).not.toContain("[DEMO]")
  await b.page.goto("/#/queue")
  await expect(b.page.getByText("Nothing is waiting on you")).toBeVisible()
  await a.ctx.close()
  await b.ctx.close()
})

test("another business's bid, approval and documents cannot be read, guessed or changed by id", async () => {
  const mine = await apiAs(OWNER)
  const theirs = await apiAs(OTHER_OWNER)
  const bids = (await (await mine.get("/bids", { params: { limit: 100 } })).json()).bids as { id: string; solicitation_number: string }[]
  const demo = bids.find((b) => b.solicitation_number === "DEMO-005")!.id
  const approvals = (await (await mine.get("/approvals")).json()).approvals as { id: string; artifact_hash: string; checkpoint_type: string }[]
  const gate = approvals.find((a) => a.checkpoint_type === "submission")!
  expect(gate, "a pending final-send approval to attack").toBeTruthy()

  const attempts: [string, () => Promise<{ status(): number; text(): Promise<string> }>][] = [
    ["read the bid", () => theirs.get(`/bids/${demo}`)],
    ["read its sections", () => theirs.get(`/bids/${demo}/sections`)],
    ["read its price", () => theirs.get(`/bids/${demo}/price`)],
    ["read its package", () => theirs.get(`/bids/${demo}/package`)],
    ["read its documents", () => theirs.get(`/bids/${demo}/documents`)],
    ["write a section", () => theirs.put(`/bids/${demo}/sections/1`, { data: { content: "defaced", expected_version: 0 } })],
    ["approve its gate", () => theirs.post(`/approvals/${gate.id}/approve`, { data: { artifact_hash: gate.artifact_hash } })],
    ["reject its gate", () => theirs.post(`/approvals/${gate.id}/reject`, { data: { notes: "no" } })],
    ["opt it in to unattended driving", () => theirs.put(`/bids/${demo}/autodrive`, { data: { enabled: true } })],
  ]
  const random = "00000000-0000-4000-8000-00000000dead"
  for (const [what, run] of attempts) {
    const r = await run()
    expect([403, 404, 405, 422], `${what} answered ${r.status()}`).toContain(r.status())
    expect(await r.text()).not.toMatch(/\[DEMO\]|Help desk/)
  }
  // a real id of someone else's and an id that does not exist look exactly the same
  const foreign = await theirs.get(`/bids/${demo}`)
  const nothing = await theirs.get(`/bids/${random}`)
  expect(foreign.status()).toBe(nothing.status())
  expect(await foreign.json()).toEqual(await nothing.json())
  // nothing of theirs leaked into any list they can read, and nothing of mine was changed
  const theirList = JSON.stringify(await (await theirs.get("/bids", { params: { limit: 100 } })).json())
  expect(theirList).not.toContain(demo)
  expect(theirList).not.toContain("[DEMO]")
  const still = await (await mine.get(`/bids/${demo}`)).json()
  expect(JSON.stringify(still)).not.toContain("defaced")
  // the approval they tried to decide is still waiting, exactly as it was
  const after = (await (await mine.get("/approvals")).json()).approvals as { id: string; status: string; artifact_hash: string }[]
  const same = after.find((a) => a.id === gate.id)!
  expect(same.status).toBe("pending")
  expect(same.artifact_hash).toBe(gate.artifact_hash)
  // and they cannot see my audit trail, my users, or my controls as theirs
  const audit = JSON.stringify(await (await theirs.get("/audit")).json())
  expect(audit).not.toContain("approver@example.test")
  const users = JSON.stringify(await (await theirs.get("/tenant/users")).json())
  expect(users).not.toContain("approver@example.test")
})

test("a business's page cannot be pointed at another's bid by editing the address", async ({ browser }) => {
  const mine = await apiAs(OWNER)
  const bids = (await (await mine.get("/bids", { params: { limit: 100 } })).json()).bids as { id: string; solicitation_number: string }[]
  const demo = bids.find((b) => b.solicitation_number === "DEMO-005")!.id
  const { ctx, page } = await signedInPage(browser, OTHER_OWNER)
  await page.goto(`/#/bids/${demo}`)
  await page.waitForTimeout(1200)
  const body = await page.content()
  expect(body).not.toContain("Help desk services")
  expect(body).not.toContain("[DEMO]")
  await ctx.close()
})

test("a business's session opens nothing in the platform area, and platform staff have no business session", async ({ request }) => {
  const mine = await apiAs(OWNER)
  expect([401, 403]).toContain((await mine.get("http://127.0.0.1:8765/api/platform/tenants")).status())
  expect([401, 403]).toContain((await mine.get("http://127.0.0.1:8765/api/platform/metering?start=2026-01-01&end=2026-02-01")).status())
  const staff = await request.post("http://127.0.0.1:8765/api/platform/auth/login", { data: { email: "staff@example.test", password: "dev-only-password-not-a-secret-42" } })
  expect(staff.status()).toBe(200)
  expect(Object.keys(await staff.json())).toEqual(["mfa"]) // the password gets staff a challenge, never a session
  expect(staff.headers()["set-cookie"]).toBeUndefined()
  const asBusiness = await request.post("http://127.0.0.1:8765/api/auth/login", { data: { email: "staff@example.test", password: "dev-only-password-not-a-secret-42", transport: "bearer" } })
  expect(asBusiness.status()).toBe(401) // a staff account is not a business user
})
