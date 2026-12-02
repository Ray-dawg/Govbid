import { expect, test } from "@playwright/test"
import { OWNER, PASSWORD, signIn } from "./helpers"

// Signing in and out, as a person does it in a real browser. The session is an HttpOnly cookie the page cannot
// read; the page holds only a CSRF token, and every change must carry it.

test("a wrong password is refused in words and signs nobody in", async ({ page }) => {
  await signIn(page, OWNER, "not the password at all")
  await expect(page.locator("form").getByRole("alert")).toContainText("do not match")
  await expect(page.getByRole("button", { name: "Sign out" })).toHaveCount(0)
  expect((await page.context().cookies()).filter((c) => c.name === "govbid_session")).toHaveLength(0)
})

test("signing in sets an HttpOnly, strict-same-site session cookie that script cannot read", async ({ page, context }) => {
  await signIn(page, OWNER)
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible()
  const cookies = await context.cookies()
  const session = cookies.find((c) => c.name === "govbid_session")
  expect(session, "a session cookie").toBeTruthy()
  expect(session!.httpOnly).toBe(true)
  expect(session!.sameSite).toBe("Strict")
  // the page's own script sees the CSRF token (it must send it) and never the session
  const visible = await page.evaluate(() => document.cookie)
  expect(visible).toContain("govbid_csrf=")
  expect(visible).not.toContain("govbid_session")
  // nothing secret is parked in browser storage either
  const stored = await page.evaluate(() => JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage }))
  expect(stored).not.toContain(session!.value)
  expect(stored.toLowerCase()).not.toContain("password")
})

test("a change made without the CSRF token is refused, with it is accepted", async ({ page }) => {
  await signIn(page, OWNER)
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible()
  const result = await page.evaluate(async () => {
    const csrf = document.cookie.split("; ").find((c) => c.startsWith("govbid_csrf="))!.split("=")[1]
    const without = await fetch("/api/controls", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ dry_run: true }) })
    const wrong = await fetch("/api/controls", { method: "PUT", headers: { "Content-Type": "application/json", "X-CSRF-Token": "nope" }, body: JSON.stringify({ dry_run: true }) })
    const right = await fetch("/api/controls", { method: "PUT", headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf }, body: JSON.stringify({ dry_run: true }) })
    return [without.status, wrong.status, right.status]
  })
  expect(result).toEqual([403, 403, 200])
})

test("signing out ends the session at the server, not just in the page", async ({ page, context }) => {
  await signIn(page, OWNER)
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible()
  const before = (await context.cookies()).find((c) => c.name === "govbid_session")!.value
  await page.getByRole("button", { name: "Sign out" }).click()
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible()
  // the old cookie, replayed by hand, is worthless
  const replay = await page.request.get("http://127.0.0.1:8765/api/auth/me", { headers: { Cookie: `govbid_session=${before}` } })
  expect(replay.status()).toBe(401)
  // and a fresh sign-in still works
  await signIn(page, OWNER, PASSWORD)
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible()
})
