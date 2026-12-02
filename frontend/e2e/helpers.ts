import { expect, request as pwRequest, type APIRequestContext, type Browser, type BrowserContext, type Page } from "@playwright/test"

// The accounts scripts/e2e_stack.py creates. All share one password; none is a real credential.
export const PASSWORD = "dev-only-password-not-a-secret-42"
export const OWNER = "dev@example.test"
export const OTHER_OWNER = "other@example.test"
export const APPROVER = "approver@example.test" // may approve the earlier steps; may NOT release a bid
export const RELEASER = "releaser@example.test" // an approver the owner has given the release permission to
export const VIEWER = "viewer@example.test"
export const STAFF = "staff@example.test"
export const OTHER_MARKER = "OTHER-BUSINESS CONFIDENTIAL BID"

export const API = "http://127.0.0.1:8765/api"

/** Sign in through the page, as a person does. */
export async function signIn(page: Page, email: string, password = PASSWORD) {
  await page.goto("/")
  await page.getByLabel("Email").fill(email)
  await page.getByLabel("Password").fill(password)
  await page.getByRole("button", { name: "Sign in" }).click()
}

export async function signedInPage(browser: Browser, email: string): Promise<{ ctx: BrowserContext; page: Page }> {
  const ctx = await browser.newContext()
  const page = await ctx.newPage()
  await signIn(page, email)
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible()
  return { ctx, page }
}

const full = (path: string) => (path.startsWith("http") ? path : `${API}${path}`)
type Opts = Parameters<APIRequestContext["get"]>[1]

/** A small client for the API with a bearer token (no cookies): paths are relative to /api, full URLs pass through. */
export class Api {
  constructor(private readonly ctx: APIRequestContext) {}
  get = (path: string, o?: Opts) => this.ctx.get(full(path), o)
  post = (path: string, o?: Opts) => this.ctx.post(full(path), o)
  put = (path: string, o?: Opts) => this.ctx.put(full(path), o)
  patch = (path: string, o?: Opts) => this.ctx.patch(full(path), o)
  delete = (path: string, o?: Opts) => this.ctx.delete(full(path), o)
}

/** Sign in over the API as a person with a bearer token: for reading what the server holds, outside the page. */
export async function apiAs(email: string, password = PASSWORD): Promise<Api> {
  const anon = await pwRequest.newContext()
  const r = await anon.post(`${API}/auth/login`, { data: { email, password, transport: "bearer" } })
  expect(r.ok(), await r.text()).toBeTruthy()
  const token = (await r.json()).access_token as string
  await anon.dispose()
  return new Api(await pwRequest.newContext({ extraHTTPHeaders: { Authorization: `Bearer ${token}` } }))
}

export function bidIdFor(bids: { id: string; solicitation_number: string }[], solicitation: string): string {
  const b = bids.find((x) => x.solicitation_number === solicitation)
  if (!b) throw new Error(`no bid ${solicitation}`)
  return b.id
}
