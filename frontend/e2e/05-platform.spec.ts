import { expect, test } from "@playwright/test"
import { OWNER, STAFF, apiAs, saveSessionPath, staffApi } from "./helpers"

// The platform's own door: separate accounts, separate session, and no way into a business's bids without a grant
// that business's owner gave.

test("staff reach the platform area, see businesses, with the safe platform defaults", async ({ browser }) => {
  // (the staff sign-in itself, with its second factor, is 06-second-factor; this starts from the session made for real)
  const ctx = await browser.newContext({ storageState: saveSessionPath(STAFF) })
  const page = await ctx.newPage()
  await page.goto("/platform")
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible()
  await page.goto("/platform#/tenants")
  await expect(page.getByText("Demo Contracting Corp.")).toBeVisible()
  await expect(page.getByText("Other Demo Services Ltd.")).toBeVisible()
  await page.goto("/platform#/controls")
  await expect(page.getByText("Every bid is released by a person")).toBeVisible() // unattended release is off
  await expect(page.getByText("Email alerts only")).toBeVisible() // WhatsApp is off
  expect(await page.content()).not.toMatch(/\[DEMO\] /) // no business's bid titles anywhere in the platform area
  await ctx.close()
})

test("staff cannot read a business's bids until its owner grants access, then only read, and only for a while", async () => {
  const request = await staffApi()
  const tenants = (await (await request.get("/platform/tenants")).json()).tenants as { id: string; slug: string }[]
  const demo = tenants.find((t) => t.slug === "demo")!
  const none = await request.get(`/platform/support/${demo.id}/bids`)
  expect(none.status()).toBe(403)
  expect(JSON.stringify(await none.json())).toContain("no active support grant")
  const owner = await apiAs(OWNER)
  const tooLong = await owner.post("/tenant/support-grants", { data: { reason: "forever please", hours: 73 } })
  expect(tooLong.status()).toBe(422)
  const granted = await owner.post("/tenant/support-grants", { data: { reason: "help with set-up", hours: 72 } })
  expect(granted.status()).toBe(201)
  const grantId = (await granted.json()).grant.id as string
  const seen = await request.get(`/platform/support/${demo.id}/bids`)
  expect(seen.status()).toBe(200)
  // the owner can see who looked, and take the access back at any time
  const events = (await (await owner.get("/audit", { params: { event_type: "support" } })).json()).events as { subject: string }[]
  expect(events.map((e) => e.subject)).toContain("support_access")
  expect((await owner.delete(`/tenant/support-grants/${grantId}`)).status()).toBe(200)
  expect((await request.get(`/platform/support/${demo.id}/bids`)).status()).toBe(403)
})
