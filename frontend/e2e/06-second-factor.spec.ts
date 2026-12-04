import { expect, test } from "@playwright/test"
import {
  FRESH_OWNER,
  FRESH_STAFF,
  LOCKOUT_OWNER,
  OWNER,
  PASSWORD,
  RECOVERY_OWNER,
  RESET_TARGET,
  SESSION_OWNER,
  STAFF,
  apiAs,
  codeFor,
  factorOf,
  freshCode,
  problem,
  secondStep,
  setUpFactorOnPage,
  signIn,
  signedInPage,
  staffApi,
} from "./helpers"

// The second factor, in a real browser, against the real API and database, as production runs: no waiver. Every
// account here is its own person, so no spec spends another's one-time codes.

test("an owner with no second factor is made to set one up before they are in, and is asked for a code from then on", async ({ page, context }) => {
  test.setTimeout(180_000) // four codes as one person in a row: each needs a later one, so it waits for the clock
  await signIn(page, FRESH_OWNER) // the right password
  await expect(page.getByText("Set up your second factor")).toBeVisible()
  expect((await context.cookies()).filter((c) => c.name === "govbid_session"), "no session before the factor is set up").toHaveLength(0)
  expect((await page.request.get("http://127.0.0.1:8765/api/auth/me")).status()).toBe(401)

  const { secret, codes } = await setUpFactorOnPage(page, FRESH_OWNER)
  expect(codes).toHaveLength(10)
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible()
  // what the server reports about them now
  const me = await (await page.request.get("http://127.0.0.1:8765/api/auth/me")).json()
  expect(me.second_factor).toEqual({ enrolled: true, required: true, recovery_codes_left: 10 })
  expect(JSON.stringify(me)).not.toContain(secret) // the key is never shown again

  // signing in again: the password is not enough, and a code works once
  await page.getByRole("button", { name: "Sign out" }).click()
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible() // signed out for real before going on (a navigation would cancel the request)
  await signIn(page, FRESH_OWNER)
  const code = await freshCode(FRESH_OWNER, secret)
  await secondStep(page, FRESH_OWNER, code)
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible()
  await page.getByRole("button", { name: "Sign out" }).click()
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible() // signed out for real before going on (a navigation would cancel the request)
  await signIn(page, FRESH_OWNER)
  await secondStep(page, FRESH_OWNER, code) // the very same code, again
  await expect(problem(page)).toContainText("That code did not work")
  await expect(page.getByRole("button", { name: "Sign out" })).toHaveCount(0)
  await page.getByLabel("Code").fill(await freshCode(FRESH_OWNER, secret)) // the next one is fine
  await page.getByRole("button", { name: "Sign in" }).click()
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible()
})

test("wrong codes lock the account like wrong passwords do, even for someone who then has the right code", async ({ page }) => {
  await signIn(page, LOCKOUT_OWNER)
  await expect(page.getByRole("heading", { name: "One more step" })).toBeVisible()
  for (let i = 0; i < 5; i++) {
    await page.getByLabel("Code").fill("000000")
    await page.getByRole("button", { name: "Sign in" }).click()
    await expect(problem(page)).toContainText("That code did not work")
  }
  // the right code, now: refused (the account is locked), and so is a fresh start with the right password
  await page.getByLabel("Code").fill(await codeFor(LOCKOUT_OWNER))
  await page.getByRole("button", { name: "Sign in" }).click()
  await expect(problem(page)).toContainText("That code did not work")
  await expect(page.getByRole("button", { name: "Sign out" })).toHaveCount(0)
  await page.getByRole("button", { name: "Start over" }).click()
  await signIn(page, LOCKOUT_OWNER)
  await expect(page.locator("form").getByRole("alert")).toContainText("temporarily locked")
})

test("a recovery code gets someone in once, and says how many are left", async ({ page }) => {
  const codes = factorOf(RECOVERY_OWNER).recovery_codes
  await signIn(page, RECOVERY_OWNER)
  await secondStep(page, RECOVERY_OWNER, codes[0])
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible()
  await page.goto("/#/settings?tab=security")
  await expect(page.getByText("Recovery codes left")).toBeVisible()
  await expect(page.locator("dd", { hasText: /^9$/ })).toBeVisible()
  await page.getByRole("button", { name: "Sign out" }).click()
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible() // signed out for real before going on
  // the same code, again, is worth nothing
  await signIn(page, RECOVERY_OWNER)
  await secondStep(page, RECOVERY_OWNER, codes[0])
  await expect(problem(page)).toContainText("That code did not work")
  await expect(page.getByRole("button", { name: "Sign out" })).toHaveCount(0)
})

test("new recovery codes need a current code, and replace the old ones", async ({ browser }) => {
  const { ctx, page } = await signedInPage(browser, OWNER)
  await page.goto("/#/settings?tab=security")
  await expect(page.getByText("Set up", { exact: true })).toBeVisible()
  await page.getByRole("button", { name: "Get new recovery codes" }).click()
  await page.getByLabel("6-digit code").fill("000000")
  await page.getByRole("button", { name: "Get new codes" }).click()
  await expect(problem(page)).toContainText("That code did not work")
  await page.getByLabel("6-digit code").fill(await codeFor(OWNER))
  await page.getByRole("button", { name: "Get new codes" }).click()
  await expect(page.getByRole("list", { name: "Recovery codes" }).getByRole("listitem")).toHaveCount(10)
  await ctx.close()
})

test("an owner resets a colleague's second factor: the colleague is signed out and must set one up again", async ({ browser }) => {
  test.setTimeout(120_000)
  // the colleague is signed in, with their factor
  const colleague = await browser.newContext()
  const theirs = await colleague.newPage()
  await signIn(theirs, RESET_TARGET)
  await secondStep(theirs, RESET_TARGET)
  await expect(theirs.getByRole("button", { name: "Sign out" })).toBeVisible()
  const theirCookie = (await colleague.cookies()).find((c) => c.name === "govbid_session")!.value

  const owner = await signedInPage(browser, OWNER)
  await owner.page.goto("/#/settings?tab=team")
  const row = owner.page.locator("tr", { hasText: RESET_TARGET })
  await expect(row.getByText("Set up")).toBeVisible()
  await row.getByRole("button", { name: `Reset the second factor of ${RESET_TARGET}` }).click()
  const dialog = owner.page.getByRole("alertdialog")
  await expect(dialog.getByText(/Platform support cannot do this/)).toBeVisible()
  await expect(dialog.getByRole("button", { name: "Reset second factor" })).toBeDisabled() // a reason is required
  await dialog.getByLabel(/Why/).fill("lost their phone and their codes; called them back on the number we hold")
  await dialog.getByRole("button", { name: "Reset second factor" }).click()
  await expect(row.getByText("Required, not set up")).toBeVisible()

  // their session ended at the server, and the password gets them the setup screen, not the app
  const replay = await owner.page.request.get("http://127.0.0.1:8765/api/auth/me", { headers: { Cookie: `govbid_session=${theirCookie}` } })
  expect(replay.status()).toBe(401)
  await theirs.reload()
  await expect(theirs.getByRole("button", { name: "Sign in" })).toBeVisible()
  await theirs.getByLabel("Email").fill(RESET_TARGET)
  await theirs.getByLabel("Password").fill(PASSWORD)
  await theirs.getByRole("button", { name: "Sign in" }).click()
  await setUpFactorOnPage(theirs, RESET_TARGET)
  await expect(theirs.getByRole("button", { name: "Sign out" })).toBeVisible()

  // it is in the business's audit log, with who and why
  const api = await apiAs(OWNER)
  const events = (await (await api.get("/audit", { params: { event_type: "auth" } })).json()).events as { subject: string; actor: string; detail: Record<string, string> }[]
  const reset = events.find((e) => e.subject === "mfa_reset")
  expect(reset?.actor).toContain(OWNER)
  expect(reset?.detail.via).toBe("owner")
  expect(reset?.detail.reason).toContain("called them back")
  await owner.ctx.close()
  await colleague.close()
})

test("platform staff need a second factor too: the password gets a setup screen first, and a code ever after", async ({ page, context }) => {
  test.setTimeout(120_000)
  await page.goto("/platform")
  await page.getByLabel("Email").fill(FRESH_STAFF)
  await page.getByLabel("Password").fill(PASSWORD)
  await page.getByRole("button", { name: "Sign in" }).click()
  await expect(page.getByText("Set up your second factor")).toBeVisible()
  expect((await context.cookies()).filter((c) => c.name === "govbid_platform_session")).toHaveLength(0)
  expect((await page.request.get("http://127.0.0.1:8765/api/platform/auth/me")).status()).toBe(401)
  const { secret } = await setUpFactorOnPage(page, FRESH_STAFF)
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible()
  await page.getByRole("button", { name: "Sign out" }).click()
  // wait for the sign-in screen: until it is there, "Email" can be the owner-email box of the page being left
  await expect(page.getByRole("heading", { name: "Platform staff sign-in" })).toBeVisible()
  await page.getByLabel("Email").fill(FRESH_STAFF)
  await page.getByLabel("Password").fill(PASSWORD)
  await page.getByRole("button", { name: "Sign in" }).click()
  await expect(page.getByRole("heading", { name: "One more step" })).toBeVisible()
  await page.getByLabel("Code").fill(await freshCode(FRESH_STAFF, secret))
  await page.getByRole("button", { name: "Sign in" }).click()
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible()
  // and their own Security screen says so
  await page.goto("/platform#/security")
  await expect(page.getByText("Required")).toBeVisible()
  await expect(page.getByText("Set up", { exact: true })).toBeVisible()
})

test("a support grant cannot reset anyone's second factor: platform staff with a grant can read, and nothing more", async () => {
  const owner = await apiAs(OWNER)
  const staff = await staffApi()
  const tenants = (await (await staff.get("/platform/tenants")).json()).tenants as { id: string; slug: string }[]
  const demo = tenants.find((t) => t.slug === "demo")!
  const users = (await (await owner.get("/tenant/users")).json()).users as { id: string; email: string; mfa_enrolled: boolean }[]
  const victim = users.find((u) => u.email === SESSION_OWNER)!
  expect(victim.mfa_enrolled).toBe(true)

  const granted = await owner.post("/tenant/support-grants", { data: { reason: "look at my bids please", hours: 24 } })
  expect(granted.status()).toBe(201)
  const grantId = (await granted.json()).grant.id as string
  try {
    expect((await staff.get(`/platform/support/${demo.id}/bids`)).status()).toBe(200) // the grant works, for reading
    const attempts: [string, string, unknown?][] = [
      ["POST", `/tenant/users/${victim.id}/mfa/reset`, { reason: "support says so" }],
      ["POST", `/platform/tenants/${demo.id}/users/${victim.id}/mfa/reset`, { reason: "support says so" }],
      ["POST", `/platform/support/${demo.id}/users/${victim.id}/mfa/reset`, { reason: "support says so" }],
      ["DELETE", `/platform/tenants/${demo.id}/users/${victim.id}/mfa`],
      ["PATCH", `/tenant/users/${victim.id}`, { role: "viewer" }],
    ]
    for (const [method, path, data] of attempts) {
      const r = await staff.status(method, path, data)
      expect([401, 403, 404, 405, 422], `${method} ${path} answered ${r}`).toContain(r)
    }
  } finally {
    await owner.delete(`/tenant/support-grants/${grantId}`)
  }
  // their factor is exactly as it was
  const after = (await (await owner.get("/tenant/users")).json()).users as { email: string; mfa_enrolled: boolean }[]
  expect(after.find((u) => u.email === SESSION_OWNER)!.mfa_enrolled).toBe(true)
  // and it is the platform's own door that is closed to a business user's session
  expect((await owner.get("http://127.0.0.1:8765/api/platform/auth/me")).status()).toBe(401)
  expect(STAFF).toBeTruthy()
})
