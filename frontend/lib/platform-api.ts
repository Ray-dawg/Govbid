// The platform administration area's own, small API client.
//
// Platform staff are a different kind of account from tenant users, and this module shares nothing with the
// tenant app's client (lib/api.ts): not the session, not the token storage, not the 401 event.
//
//  * Same-origin: requests go to /api/platform/... and Next rewrites them to the API (next.config.mjs).
//  * The session is an HttpOnly cookie (govbid_platform_session) that JavaScript cannot read. A readable CSRF
//    cookie (govbid_platform_csrf) is echoed back in the X-CSRF-Token header on every change (POST, PUT, PATCH,
//    DELETE) and never on a read. No Authorization header is ever sent; nothing is kept in sessionStorage or
//    localStorage; the csrf_token in the login answer is deliberately ignored (the cookie is the one source).
//  * Errors are honest. A failed request is a PlatformError carrying the server's own explanation; nothing
//    here turns a failure into an empty result.

export const PLATFORM_CSRF_COOKIE = "govbid_platform_csrf"
export const PLATFORM_CSRF_HEADER = "X-CSRF-Token"
export const PLATFORM_UNAUTHORIZED_EVENT = "govbid:platform-unauthorized"

export class PlatformError extends Error {
  status: number
  detail: string
  constructor(status: number, detail: string) {
    super(detail)
    this.name = "PlatformError"
    this.status = status
    this.detail = detail
  }
}

/** The server's explanation, whatever shape it came in (a string, or FastAPI's list of field problems). */
export function explainPlatform(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "detail" in body) {
    const d = (body as { detail: unknown }).detail
    if (typeof d === "string") return d
    if (Array.isArray(d)) {
      const parts = d.map((e: unknown) => {
        if (e && typeof e === "object" && "msg" in e) {
          const item = e as { msg: unknown; loc?: unknown }
          const loc = Array.isArray(item.loc) ? item.loc.filter((p) => p !== "body").join(".") : ""
          return loc ? `${loc}: ${String(item.msg)}` : String(item.msg)
        }
        return String(e)
      })
      if (parts.length) return parts.join("; ")
    }
  }
  return fallback
}

/** Read one cookie by name (the CSRF cookie is deliberately readable; the session cookie is not). */
export function readCookie(name: string): string | null {
  if (typeof document === "undefined") return null
  for (const part of document.cookie.split(";")) {
    const eq = part.indexOf("=")
    if (eq < 0) continue
    if (part.slice(0, eq).trim() === name) {
      try {
        return decodeURIComponent(part.slice(eq + 1).trim())
      } catch {
        return part.slice(eq + 1).trim()
      }
    }
  }
  return null
}

type Query = Record<string, string | number | boolean | null | undefined>

function withQuery(path: string, query?: Query): string {
  if (!query) return path
  const params = new URLSearchParams()
  for (const [k, v] of Object.entries(query)) {
    if (v === undefined || v === null || v === "") continue
    params.set(k, String(v))
  }
  const s = params.toString()
  return s ? `${path}?${s}` : path
}

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"])

/** Paths whose 401 answers the caller ("wrong password", "that code did not work", "not signed in yet"). */
const OWN_401 = new Set(["/auth/login", "/auth/me", "/auth/mfa/verify", "/auth/mfa/challenge/enrol/begin", "/auth/mfa/challenge/enrol/confirm"])

async function request<T>(method: string, path: string, body?: unknown, query?: Query): Promise<T> {
  const headers: Record<string, string> = {}
  if (!SAFE_METHODS.has(method)) {
    const csrf = readCookie(PLATFORM_CSRF_COOKIE)
    if (csrf) headers[PLATFORM_CSRF_HEADER] = csrf
  }
  let payload: string | undefined
  if (body !== undefined) {
    headers["Content-Type"] = "application/json"
    payload = JSON.stringify(body)
  }
  let res: Response
  try {
    res = await fetch(`/api/platform${withQuery(path, query)}`, {
      method,
      headers,
      body: payload,
      credentials: "same-origin",
      cache: "no-store",
    })
  } catch {
    throw new PlatformError(0, "Cannot reach the GovBid server. Check that it is running, then try again.")
  }
  let data: unknown = null
  const text = await res.text()
  let unreadable = false
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      unreadable = true
    }
  }
  if (res.ok && (unreadable || (method === "GET" && !text))) {
    // A success that carries nothing readable is not a success we can show: fail closed, say so.
    throw new PlatformError(502, "The server's answer could not be read, so nothing is shown. Try again.")
  }
  if (!res.ok) {
    // 401 on sign-in means "wrong password" (or "that code did not work" on its second step); 401 on the start-up
    // check means "not signed in yet". None of these is a session that ended. Anywhere else it is, and the whole
    // area goes back to the sign-in screen.
    if (res.status === 401 && !OWN_401.has(path) && typeof window !== "undefined") {
      window.dispatchEvent(new Event(PLATFORM_UNAUTHORIZED_EVENT))
    }
    const fallback =
      res.status === 401
        ? "Your platform session has ended. Sign in again."
        : res.status === 403
          ? "The platform refused this request."
          : res.status === 429
            ? "Too many requests. Wait a moment and try again."
            : res.status >= 500
              ? "The server hit an error. Nothing was changed that you can rely on; check and retry."
              : `The request failed (${res.status}).`
    throw new PlatformError(res.status, explainPlatform(data, fallback))
  }
  return (data ?? {}) as T
}

// ---------------------------------------------------------------------------------------------- types

export interface PlatformStaff {
  id: string
  email: string
  /** every member of the staff must have one */
  second_factor?: { enrolled: boolean; required: boolean; recovery_codes_left: number }
}

export interface LoginAnswer {
  expires_at: string
  csrf_token?: string
  staff: PlatformStaff
}

/** A correct password does not sign staff in: the server answers with a challenge for the second step instead. */
export interface PlatformMfaChallenge {
  kind: "verify" | "enrol"
  challenge: string
  expires_in: number
}

export type PlatformLoginOutcome = LoginAnswer | { mfa: PlatformMfaChallenge }

export interface PlatformEnrolment {
  secret: string
  uri: string
  issuer: string
  account: string
}

export type TenantStatus = "active" | "suspended" | "terminated" | "deleted"

export interface Tenant {
  id: string
  slug: string
  name: string
  status: TenantStatus
  suspended_at: string | null
  suspended_reason: string | null
  /** set once the business is closed; deletion falls due on deletion_due_at */
  terminated_at?: string | null
  terminated_reason?: string | null
  deletion_due_at?: string | null
  deleted_at?: string | null
  created_at: string
  created_by: string | null
}

export interface NewTenant {
  slug: string
  name: string
  owner_email?: string
  owner_password?: string
}

export interface UsageRow {
  tenant_id: string
  calls: number
  input_tokens: number
  output_tokens: number
  /** a number, or a string when the server sends an exact decimal */
  cost_usd: number | string | null
  unpriced: boolean
}

export interface UsageAnswer {
  since: string
  usage: UsageRow[]
}

export interface TenantHealth {
  tenant_id: string
  bids: number
  queued_jobs: number
  running_jobs: number
  failed_jobs: number
  open_escalations: number
  users: number
  audit_chain_intact: boolean
}

export interface Overlap {
  solicitation_key: string
  tenant_ids: string[]
  bids: number
}

export interface PlatformControls {
  kill_switch: boolean
  daily_token_ceiling: number | null
  daily_spend_ceiling_usd: number | string | null
  /** OFF unless the platform turns it on: every bid is released by a person */
  unattended_release_enabled: boolean
  /** OFF unless the platform turns it on: businesses get email alerts only */
  whatsapp_enabled: boolean
  /** days a closed business is kept before it is deleted for good */
  retention_days: number
  updated_at: string | null
  updated_by: string | null
}

/** Only what changed; the server treats a missing field as "leave it". */
export interface ControlsChange {
  kill_switch?: boolean
  daily_token_ceiling?: number
  daily_spend_ceiling_usd?: number
  unattended_release_enabled?: boolean
  whatsapp_enabled?: boolean
  retention_days?: number
}

export interface PlatformAuditEvent {
  seq: number
  occurred_at: string
  event_type: string
  actor: string | null
  tenant_id: string | null
  subject: string | null
  detail: unknown
  row_hash: string | null
}

export interface AuditPage {
  events: PlatformAuditEvent[]
  count: number
}

export interface AuditVerification {
  intact: boolean
  problems: { bad_seq: number; reason: string }[]
}

/** The public-feed ingestion runs. Their exact fields are the server's; the screen shows what is there. */
export type IngestionRun = Record<string, unknown>

export type IngestionFeed = "open" | "new"

// ------------------------------------------------------------------------------------------ endpoints

export const platformApi = {
  login: (email: string, password: string) => request<PlatformLoginOutcome>("POST", "/auth/login", { email, password }),
  mfaVerify: (challenge: string, code: string) => request<LoginAnswer>("POST", "/auth/mfa/verify", { challenge, code }),
  mfaEnrolBegin: (challenge: string) => request<PlatformEnrolment>("POST", "/auth/mfa/challenge/enrol/begin", { challenge }),
  mfaEnrolConfirm: (challenge: string, code: string) =>
    request<LoginAnswer & { recovery_codes: string[] }>("POST", "/auth/mfa/challenge/enrol/confirm", { challenge, code }),
  // for a signed-in member of the staff (the Security screen)
  mfaBegin: (code?: string) => request<PlatformEnrolment>("POST", "/auth/mfa/enrol/begin", code ? { code } : {}),
  mfaConfirm: (code: string) => request<{ recovery_codes: string[] }>("POST", "/auth/mfa/enrol/confirm", { code }),
  mfaRecoveryCodes: (code: string) => request<{ recovery_codes: string[] }>("POST", "/auth/mfa/recovery-codes", { code }),
  me: () => request<PlatformStaff>("GET", "/auth/me"),
  logout: () => request<Record<string, unknown>>("POST", "/auth/logout"),

  listTenants: () => request<{ tenants: Tenant[] }>("GET", "/tenants"),
  createTenant: (body: NewTenant) => request<{ tenant: Tenant }>("POST", "/tenants", body),
  suspendTenant: (id: string, reason: string) =>
    request<{ tenant: Tenant }>("POST", `/tenants/${encodeURIComponent(id)}/suspend`, { reason }),
  terminateTenant: (id: string, reason: string, exportConfirmedBy: string) =>
    request<{ tenant: Tenant }>("POST", `/tenants/${encodeURIComponent(id)}/terminate`, {
      reason,
      export_confirmed_by: exportConfirmedBy,
    }),
  reinstateTenant: (id: string, reason: string) =>
    request<{ tenant: Tenant }>("POST", `/tenants/${encodeURIComponent(id)}/reinstate`, { reason }),
  resumeTenant: (id: string) => request<{ tenant: Tenant }>("POST", `/tenants/${encodeURIComponent(id)}/resume`, {}),

  usage: (days: number) => request<UsageAnswer>("GET", "/usage", undefined, { days }),
  health: () => request<{ tenants: TenantHealth[] }>("GET", "/health"),
  overlaps: () => request<{ overlaps: Overlap[] }>("GET", "/overlaps"),

  controls: () => request<{ controls: PlatformControls }>("GET", "/controls"),
  updateControls: (change: ControlsChange) => request<{ controls: PlatformControls }>("PUT", "/controls", change),

  audit: (q: { limit: number; offset: number; tenant_id?: string }) => request<AuditPage>("GET", "/audit", undefined, q),
  verifyAudit: () => request<AuditVerification>("GET", "/audit/verify"),

  ingestionRuns: () => request<{ runs: IngestionRun[] }>("GET", "/ingestion/runs"),
  startIngestion: (feed: IngestionFeed) => request<{ started: boolean; feed: string }>("POST", "/ingestion/runs", { feed }),

  // Support access: only inside a grant the business's owner gave. 403 with the server's words when there is none.
  supportBids: (tenantId: string) => request<unknown>("GET", `/support/${encodeURIComponent(tenantId)}/bids`),
  supportAudit: (tenantId: string) => request<unknown>("GET", `/support/${encodeURIComponent(tenantId)}/audit`),
  exportTenant: (tenantId: string) => request<unknown>("GET", `/tenants/${encodeURIComponent(tenantId)}/export`),
}
