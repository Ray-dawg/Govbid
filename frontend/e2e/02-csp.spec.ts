import { expect, test } from "@playwright/test"
import { OWNER, saveSessionPath } from "./helpers"

// The Content-Security-Policy, in a real browser, on the production build: scripts run only with this request's
// one-time nonce, and a script written into the page does not run.

test("every page load gets its own nonce, in the header, on the scripts the page runs", async ({ request, page }) => {
  const a = await request.get("/")
  const b = await request.get("/")
  const cspA = a.headers()["content-security-policy"]
  const cspB = b.headers()["content-security-policy"]
  expect(cspA).toBeTruthy()
  const nonce = (csp: string) => /script-src[^;]*'nonce-([^']+)'/.exec(csp)![1]
  expect(nonce(cspA)).not.toEqual(nonce(cspB)) // a new one every time
  expect(cspA).not.toMatch(/script-src[^;]*'unsafe-inline'/)
  expect(cspA).not.toMatch(/script-src[^;]*'unsafe-eval'/) // production build
  expect(cspA).toContain("object-src 'none'")
  expect(cspA).toContain("frame-ancestors 'none'")

  const html = await a.text()
  const tags = [...html.matchAll(/<script\b[^>]*>/g)].map((m) => m[0])
  expect(tags.length).toBeGreaterThan(0)
  for (const tag of tags) {
    expect(tag, `script tag without a nonce: ${tag}`).toContain(`nonce="${nonce(cspA)}"`)
  }
  expect(html).not.toMatch(/\son[a-z]+\s*=\s*["']/i) // no inline event handlers (onclick=...)
  expect(html).not.toMatch(/javascript:/i)
  await page.goto("/")
})

test("the app runs under the policy with no violations, signed out and signed in", async ({ browser }) => {
  // signed out, then signed in with the session made for real at the start of the run (password and a code)
  const ctx = await browser.newContext({ storageState: saveSessionPath(OWNER) })
  const page = await ctx.newPage()
  const problems: string[] = []
  page.on("console", (m) => {
    if (/content security policy|refused to (execute|load|apply)/i.test(m.text())) problems.push(m.text())
  })
  page.on("pageerror", (e) => problems.push(String(e)))
  await page.goto("/")
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible()
  const signedOut = await browser.newPage()
  signedOut.on("console", (m) => {
    if (/content security policy|refused to (execute|load|apply)/i.test(m.text())) problems.push(m.text())
  })
  await signedOut.goto("/")
  await expect(signedOut.getByRole("button", { name: "Sign in" })).toBeVisible()
  await signedOut.close()
  for (const hash of ["#/queue", "#/pipeline", "#/settings", "#/knowledge"]) {
    await page.evaluate((h) => (window.location.hash = h), hash)
    await page.waitForTimeout(400)
  }
  expect(problems).toEqual([])
  await ctx.close()
})

test("HTML an attacker gets into the page, a script or an event handler, is blocked and does not run", async ({ page }) => {
  // The attack the policy exists for: markup that reaches the browser's parser without this request's nonce.
  // (A script that the app's own trusted code creates is allowed on purpose, 'strict-dynamic'; an attacker's
  // markup is not trusted code.) Here the page's HTML is altered on the way in, as a stored or reflected injection would.
  const violations: string[] = []
  await page.exposeFunction("report", (v: string) => violations.push(v))
  await page.addInitScript(() => {
    document.addEventListener("securitypolicyviolation", (e) => (window as unknown as { report: (v: string) => void }).report(e.violatedDirective))
  })
  await page.route("**/", async (route) => {
    const response = await route.fetch()
    const html = (await response.text()).replace(
      "</body>",
      '<script>window.__injected = true</script><img src="x:broken" onerror="window.__handler = true"><a id="evil" href="javascript:window.__href = true">x</a></body>',
    )
    await route.fulfill({ response, body: html })
  })
  await page.goto("/")
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible() // the app itself still runs: its scripts carry the nonce
  await page.evaluate(() => (document.getElementById("evil") as HTMLAnchorElement | null)?.click())
  await page.waitForTimeout(500)
  const ran = await page.evaluate(() => {
    const w = window as unknown as { __injected?: boolean; __handler?: boolean; __href?: boolean }
    return { script: !!w.__injected, handler: !!w.__handler, href: !!w.__href }
  })
  expect(ran).toEqual({ script: false, handler: false, href: false })
  expect(violations.filter((v) => v.startsWith("script-src")).length).toBeGreaterThanOrEqual(2)
})

test("the page cannot be framed, and talks only to its own origin", async ({ request }) => {
  const r = await request.get("/")
  const h = r.headers()
  expect(h["x-frame-options"]).toBe("DENY")
  expect(h["x-content-type-options"]).toBe("nosniff")
  expect(h["referrer-policy"]).toBe("no-referrer")
  expect(h["content-security-policy"]).toContain("connect-src 'self'")
})
