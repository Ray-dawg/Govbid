import { createHash, createHmac } from "node:crypto"
import fs from "node:fs"
import path from "node:path"
import { expect, request as pwRequest, type APIRequestContext, type Browser, type BrowserContext, type Page } from "@playwright/test"

// The accounts scripts/e2e_stack.py creates. All share one password; none is a real credential.
export const PASSWORD = "dev-only-password-not-a-secret-42"
export const OWNER = "dev@example.test"
export const OTHER_OWNER = "other@example.test"
export const APPROVER = "approver@example.test" // may approve the earlier steps; may NOT release a bid (no second factor needed)
export const RELEASER = "releaser@example.test" // an approver the owner has given the release permission to (needs a second factor)
export const VIEWER = "viewer@example.test"
export const STAFF = "staff@example.test"
// accounts the second-factor specs use, each its own person so no spec spends another's one-time codes
export const SESSION_OWNER = "session-owner@example.test"
export const RECOVERY_OWNER = "recovery-owner@example.test"
export const LOCKOUT_OWNER = "lockout-owner@example.test"
export const RESET_TARGET = "reset-target@example.test"
export const FRESH_OWNER = "fresh-owner@example.test" // an owner with NO second factor yet
export const FRESH_STAFF = "fresh-staff@example.test"
export const OTHER_MARKER = "OTHER-BUSINESS CONFIDENTIAL BID"

export const API = "http://127.0.0.1:8765/api"

// ------------------------------------------------------------------------------------------ the second factor
// The same arithmetic an authenticator app does (RFC 6238: HMAC-SHA1, 6 digits, 30-second steps). The secrets are the
// ones the seed set up through the product's own calls, in a throwaway file.

export const FACTORS_FILE = path.resolve(__dirname, "../../.e2edata/factors.json")
export const AUTH_DIR = path.resolve(__dirname, "../.auth")

export interface Factor {
  secret: string
  recovery_codes: string[]
}

export function factorOf(email: string): Factor {
  const all = JSON.parse(fs.readFileSync(FACTORS_FILE, "utf-8")) as Record<string, Factor>
  const f = all[email]
  if (!f) throw new Error(`no second factor was seeded for ${email}`)
  return f
}

function base32(secret: string): Buffer {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
  let bits = ""
  for (const ch of secret.replace(/[\s=-]/g, "").toUpperCase()) bits += alphabet.indexOf(ch).toString(2).padStart(5, "0")
  const bytes: number[] = []
  for (let i = 0; i + 8 <= bits.length; i += 8) bytes.push(parseInt(bits.slice(i, i + 8), 2))
  return Buffer.from(bytes)
}

export function hotp(secret: string, counter: number): string {
  const msg = Buffer.alloc(8)
  msg.writeBigUInt64BE(BigInt(counter))
  const h = createHmac("sha1", base32(secret)).update(msg).digest()
  const o = h[h.length - 1] & 0x0f
  const n = ((h[o] & 0x7f) << 24) | (h[o + 1] << 16) | (h[o + 2] << 8) | h[o + 3]
  return String(n % 1_000_000).padStart(6, "0")
}

const STEP = 30
// The steps already spent, per person, kept in a file: the one-time sign-ins in the setup step and in the specs are
// different processes, and a code the setup step used is spent for everyone.
const STEPS_FILE = path.join(AUTH_DIR, "steps.json")
function spent(who: string): number {
  try {
    return (JSON.parse(fs.readFileSync(STEPS_FILE, "utf-8")) as Record<string, number>)[who] ?? 0
  } catch {
    return 0
  }
}
function markSpent(who: string, step: number) {
  let all: Record<string, number> = {}
  try {
    all = JSON.parse(fs.readFileSync(STEPS_FILE, "utf-8"))
  } catch {
    /* none yet */
  }
  all[who] = step
  fs.mkdirSync(AUTH_DIR, { recursive: true })
  fs.writeFileSync(STEPS_FILE, JSON.stringify(all))
}

/**
 * A code the server will accept now. A code is single use, so a second sign-in as the same person needs a LATER
 * step than the first; the server accepts one step ahead of its own clock, so two sign-ins fit in a moment and after
 * that this waits for the clock to move on (as a person would have to).
 */
export async function freshCode(who: string, secret: string): Promise<string> {
  for (;;) {
    const now = Math.floor(Date.now() / 1000 / STEP)
    // The CURRENT step (not an earlier one): the server accepts one step either side of its own clock, so the current
    // step stays good whether the server's clock is a little behind or a little ahead of this one, or ticks over
    // between here and there. (An earlier step is only good until the server's clock moves on.)
    const want = Math.max(now, spent(who) + 1)
    if (want <= now + 1) {
      markSpent(who, want)
      return hotp(secret, want)
    }
    await new Promise((r) => setTimeout(r, 1000))
  }
}

export const codeFor = async (email: string) => freshCode(email, factorOf(email).secret)

// ------------------------------------------------------------------------------------------ signing in

/** Password only, as a person types it: for the accounts that need nothing more, and for the screens before the second step. */
export async function signIn(page: Page, email: string, password = PASSWORD) {
  await page.goto("/")
  await page.getByLabel("Email").fill(email)
  await page.getByLabel("Password").fill(password)
  await page.getByRole("button", { name: "Sign in" }).click()
}

/** The second step, for someone who already has a factor: the code the authenticator shows now. */
export async function secondStep(page: Page, email: string, code?: string) {
  await expect(page.getByRole("heading", { name: "One more step" })).toBeVisible()
  await page.getByLabel("Code").fill(code ?? (await codeFor(email)))
  await page.getByRole("button", { name: "Sign in" }).click()
}

/** The app's own error message on screen (not the route announcer Next puts on every page, which is also an alert). */
export const problem = (page: Page) => page.locator('[role="alert"]:not([id="__next-route-announcer__"])')

/** The whole sign-in for someone who has a second factor: the password, then a code. */
export async function signInWithFactor(page: Page, email: string) {
  await signIn(page, email)
  await secondStep(page, email)
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible()
}

/**
 * A person who must have a second factor and has none, on the screen that asks them to set one up: show the key, type
 * the code an authenticator would show for it, save the recovery codes, continue. Returns what they would now hold.
 */
export async function setUpFactorOnPage(page: Page, who: string): Promise<{ secret: string; codes: string[] }> {
  await expect(page.getByText("Set up your second factor")).toBeVisible()
  await page.getByRole("button", { name: "Show my setup key" }).click()
  const secret = (await page.getByLabel("Setup key").innerText()).replace(/\s+/g, "")
  await page.getByLabel("6-digit code").fill(await freshCode(who, secret))
  await page.getByRole("button", { name: "Confirm and continue" }).click()
  const list = page.getByRole("list", { name: "Recovery codes" })
  await expect(list).toBeVisible()
  const codes = (await list.getByRole("listitem").allInnerTexts()).map((c) => c.trim())
  await page.getByLabel(/I have saved these codes/).check()
  await page.getByRole("button", { name: "Continue" }).click()
  return { secret, codes }
}

const stateFile = (email: string) => path.join(AUTH_DIR, `${email}.json`)
/** The kept session of an account that needs a second factor (made for real at the start of the run). */
export const saveSessionPath = stateFile

/** Sign in once per run, for real (password, then a code), and keep the session for the specs that are not about signing in. */
export async function saveSession(browser: Browser, baseURL: string, email: string, where: "app" | "platform") {
  const ctx = await browser.newContext({ baseURL })
  const page = await ctx.newPage()
  await page.goto(where === "app" ? "/" : "/platform")
  await page.getByLabel("Email").fill(email)
  await page.getByLabel("Password").fill(PASSWORD)
  await page.getByRole("button", { name: "Sign in" }).click()
  await expect(page.getByRole("heading", { name: "One more step" })).toBeVisible()
  await page.getByLabel("Code").fill(await codeFor(email))
  await page.getByRole("button", { name: "Sign in" }).click()
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible()
  fs.mkdirSync(AUTH_DIR, { recursive: true })
  await ctx.storageState({ path: stateFile(email) })
  await ctx.close()
}

export async function signedInPage(browser: Browser, email: string): Promise<{ ctx: BrowserContext; page: Page }> {
  // a person who needs a second factor is signed in from the session made (for real) at the start of the run
  const kept = fs.existsSync(stateFile(email))
  const ctx = await browser.newContext(kept ? { storageState: stateFile(email) } : {})
  const page = await ctx.newPage()
  if (kept) await page.goto("/")
  else await signIn(page, email)
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible()
  return { ctx, page }
}

const full = (path: string) => (path.startsWith("http") ? path : `${API}${path}`)
type Opts = Parameters<APIRequestContext["get"]>[1]

/** A small client for the API: paths are relative to /api, full URLs pass through. */
export class Api {
  constructor(private readonly ctx: APIRequestContext) {}
  get = (path: string, o?: Opts) => this.ctx.get(full(path), o)
  post = (path: string, o?: Opts) => this.ctx.post(full(path), o)
  put = (path: string, o?: Opts) => this.ctx.put(full(path), o)
  patch = (path: string, o?: Opts) => this.ctx.patch(full(path), o)
  delete = (path: string, o?: Opts) => this.ctx.delete(full(path), o)
  /** Only the status of any call (for the specs that try things that must be refused). */
  status = async (method: string, path: string, data?: unknown) => (await this.ctx.fetch(full(path), { method, data })).status()
}

/** The CSRF value a kept session carries (the cookie the page itself would read). */
function csrfOf(email: string): string {
  const state = JSON.parse(fs.readFileSync(stateFile(email), "utf-8")) as { cookies: { name: string; value: string }[] }
  const c = state.cookies.find((x) => x.name === "govbid_csrf" || x.name === "govbid_platform_csrf")
  if (!c) throw new Error(`no CSRF cookie in the kept session of ${email}`)
  return decodeURIComponent(c.value)
}

/**
 * Talk to the API as a person. Someone who needs a second factor is the session made for real at the start of the run
 * (a cookie, with the CSRF header the page would send); anyone else signs in with their password and gets a bearer token.
 */
export async function apiAs(email: string, password = PASSWORD): Promise<Api> {
  if (fs.existsSync(stateFile(email))) {
    return new Api(await pwRequest.newContext({ storageState: stateFile(email), extraHTTPHeaders: { "X-CSRF-Token": csrfOf(email) } }))
  }
  const anon = await pwRequest.newContext()
  const r = await anon.post(`${API}/auth/login`, { data: { email, password, transport: "bearer" } })
  expect(r.ok(), await r.text()).toBeTruthy()
  const token = (await r.json()).access_token as string
  expect(token, `${email} was not signed in by the password alone`).toBeTruthy()
  await anon.dispose()
  return new Api(await pwRequest.newContext({ extraHTTPHeaders: { Authorization: `Bearer ${token}` } }))
}

/** Talk to the platform API as a member of the staff (the session made at the start of the run). */
export async function staffApi(): Promise<Api> {
  return new Api(await pwRequest.newContext({ storageState: stateFile(STAFF), extraHTTPHeaders: { "X-CSRF-Token": csrfOf(STAFF) } }))
}

export function bidIdFor(bids: { id: string; solicitation_number: string }[], solicitation: string): string {
  const b = bids.find((x) => x.solicitation_number === solicitation)
  if (!b) throw new Error(`no bid ${solicitation}`)
  return b.id
}

export const sha256 = (s: string) => createHash("sha256").update(s).digest("hex")
