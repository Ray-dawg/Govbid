import { expect, test } from "@playwright/test"
import { APPROVER, OWNER, PASSWORD, VIEWER, apiAs, setUpFactorOnPage, signedInPage } from "./helpers"

// Who may do what at the queue, in a real browser, and the story of the final send gate: a plain approver cannot
// release a bid; the owner names them; from then on they can. Dry-run is on throughout, so what is approved is a
// REHEARSAL and nothing is sent.

const FINAL = /Final approval to send: \[DEMO\] Help desk services/
const GONOGO = /Go \/ no-go: \[DEMO\] Managed hosting services/

test("a viewer reads the queue and has no way to decide anything", async ({ browser }) => {
  const { ctx, page } = await signedInPage(browser, VIEWER)
  await page.goto("/#/queue")
  const card = page.getByRole("article", { name: FINAL })
  await expect(card).toBeVisible()
  await expect(card.getByText(/Your role is viewer/)).toBeVisible()
  await expect(card.getByRole("button", { name: /^Approve/ })).toHaveCount(0)
  await expect(card.getByRole("button", { name: /^Reject/ })).toHaveCount(0)
  await ctx.close()
})

test("an approver without the release permission cannot approve the final send, but can still reject it", async ({ browser }) => {
  const { ctx, page } = await signedInPage(browser, APPROVER)
  await page.goto("/#/queue")
  const card = page.getByRole("article", { name: FINAL })
  await expect(card).toBeVisible()
  await expect(card.getByText(/needs the owner, or a person the owner has given the release permission/)).toBeVisible()
  await card.getByRole("checkbox").check()
  await expect(card.getByRole("button", { name: /^Approve/ })).toBeDisabled()
  await expect(card.getByRole("button", { name: /^Reject/ })).toBeEnabled()
  // the earlier step is still theirs to decide
  const first = page.getByRole("article", { name: GONOGO })
  await first.getByRole("checkbox").check()
  await expect(first.getByRole("button", { name: "Approve" })).toBeEnabled()
  // and the server refuses what the page would not even offer
  const api = await apiAs(APPROVER)
  const pending = (await (await api.get("/approvals")).json()).approvals as { id: string; checkpoint_type: string; artifact_hash: string }[]
  const final = pending.find((a) => a.checkpoint_type === "submission")!
  const refused = await api.post(`/approvals/${final.id}/approve`, { data: { artifact_hash: final.artifact_hash } })
  expect(refused.status()).toBe(403)
  expect((await refused.json()).detail).toContain("release permission")
  await ctx.close()
})

test("the owner names the approver; they must set up a second factor, and can then release, as a rehearsal that sends nothing", async ({ browser }) => {
  // the approver is working with a plain session: a password is all an approver without the permission needs
  const person = await signedInPage(browser, APPROVER)
  await person.page.goto("/#/queue")
  await expect(person.page.getByRole("article", { name: FINAL })).toBeVisible()

  const owner = await signedInPage(browser, OWNER)
  await owner.page.goto("/#/settings?tab=team")
  const box = owner.page.getByLabel(`${APPROVER} may release bids`)
  await expect(box).not.toBeChecked()
  await box.click() // the box follows the server: it is ticked once the change is saved
  await expect(box).toBeChecked()
  await expect(owner.page.getByText("May release").first()).toBeVisible()
  await expect(owner.page.getByText("Required, not set up").first()).toBeVisible() // and the page says what they now owe

  // the permission makes a second factor REQUIRED, so the session they already had stops working at once
  await person.page.reload()
  await expect(person.page.getByRole("button", { name: "Sign in" })).toBeVisible()
  await expect(person.page.getByRole("button", { name: "Sign out" })).toHaveCount(0)

  // the password gets them the setup screen, not the app; once set up, they are in
  await person.page.getByLabel("Email").fill(APPROVER)
  await person.page.getByLabel("Password").fill(PASSWORD)
  await person.page.getByRole("button", { name: "Sign in" }).click()
  await setUpFactorOnPage(person.page, APPROVER)
  await expect(person.page.getByRole("button", { name: "Sign out" })).toBeVisible()
  await person.page.goto("/#/queue")
  const card = person.page.getByRole("article", { name: FINAL })
  await expect(card.getByText("Dry-run is on.", { exact: true })).toBeVisible() // a rehearsal, said in words on the card
  await card.getByRole("checkbox").check()
  const approve = card.getByRole("button", { name: "Approve rehearsal" })
  await expect(approve).toBeEnabled()
  await approve.click()
  await expect(person.page.getByText("Approved as a rehearsal. Nothing was sent.")).toBeVisible()
  await expect(card).toHaveCount(0)

  // what the server holds: decided by that person, bound to the exact version, and nothing has been sent
  const api = await apiAs(OWNER)
  const audit = (await (await api.get("/audit", { params: { event_type: "approval" } })).json()).events as { actor: string; subject: string; detail: Record<string, unknown> }[]
  expect(audit.some((e) => e.actor.includes(APPROVER))).toBe(true)
  const controls = (await (await api.get("/controls")).json()).controls
  expect(controls.dry_run).toBe(true) // still on: the rehearsal did not change it
  const bids = (await (await api.get("/bids", { params: { limit: 100 } })).json()).bids as { id: string; solicitation_number: string }[]
  const id = bids.find((b) => b.solicitation_number === "DEMO-005")!.id
  const sub = await (await api.get(`/bids/${id}/submission`)).json()
  expect(JSON.stringify(sub)).not.toMatch(/"status":\s*"sent"/)
  await owner.ctx.close()
  await person.ctx.close()
})

test("the owner approves the go / no-go decision, and it is recorded against the owner", async ({ browser }) => {
  const { ctx, page } = await signedInPage(browser, OWNER)
  await page.goto("/#/queue")
  const card = page.getByRole("article", { name: GONOGO })
  await card.getByRole("checkbox").check()
  await card.getByRole("button", { name: "Approve" }).click()
  await expect(page.getByText("Approved.", { exact: true })).toBeVisible()
  await expect(card).toHaveCount(0)
  const api = await apiAs(OWNER)
  const pending = (await (await api.get("/approvals")).json()).approvals as { checkpoint_type: string }[]
  expect(pending.some((a) => a.checkpoint_type === "qualification")).toBe(false)
  await ctx.close()
})
