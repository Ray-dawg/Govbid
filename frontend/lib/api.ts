// The one place the web app talks to the backend.
//
//  * Same-origin: requests go to /api/... and Next rewrites them to the API (next.config.mjs), so there is no
//    cross-origin traffic and no CORS to configure.
//  * The session is an HttpOnly cookie the server sets. Script cannot read it, so no token lives in JavaScript,
//    sessionStorage or localStorage. The browser sends it with every same-origin request.
//  * Every request that changes something also sends X-CSRF-Token, copied from the readable `govbid_csrf`
//    cookie. (That value only proves the request came from this site; it is not a login.)
//  * Errors are honest. A failed request is an ApiError carrying the server's own explanation; nothing here
//    turns a failure into an empty result.

export const UNAUTHORIZED_EVENT = "govbid:unauthorized"
export const SUSPENDED_EVENT = "govbid:suspended"
export const CSRF_COOKIE = "govbid_csrf"
export const CSRF_HEADER = "X-CSRF-Token"

/** The CSRF value from the readable cookie, or null if there is none. */
export function csrfToken(): string | null {
  if (typeof document === "undefined") return null
  for (const part of document.cookie.split(";")) {
    const i = part.indexOf("=")
    if (i < 0) continue
    if (part.slice(0, i).trim() === CSRF_COOKIE) {
      const raw = part.slice(i + 1).trim()
      try {
        return decodeURIComponent(raw) || null
      } catch {
        return raw || null
      }
    }
  }
  return null
}

export class ApiError extends Error {
  status: number
  detail: string
  constructor(status: number, detail: string) {
    super(detail)
    this.name = "ApiError"
    this.status = status
    this.detail = detail
  }
}

/** The server's explanation, whatever shape it came in (a string, or FastAPI's list of field problems). */
export function explain(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "detail" in body) {
    const d = (body as { detail: unknown }).detail
    if (typeof d === "string") return d
    if (Array.isArray(d)) {
      const parts = d.map((e) => {
        if (e && typeof e === "object" && "msg" in e) {
          const loc = Array.isArray((e as any).loc) ? (e as any).loc.filter((p: unknown) => p !== "body").join(".") : ""
          return loc ? `${loc}: ${(e as any).msg}` : String((e as any).msg)
        }
        return String(e)
      })
      if (parts.length) return parts.join("; ")
    }
  }
  return fallback
}

type Query = Record<string, string | number | boolean | null | undefined>

function withQuery(path: string, query?: Query): string {
  if (!query) return path
  const params = new URLSearchParams()
  for (const [k, v] of Object.entries(query)) {
    // false is a real answer ("do not include closed tenders"), so it is sent; only "no value" is left out
    if (v === undefined || v === null || v === "") continue
    params.set(k, String(v))
  }
  const s = params.toString()
  return s ? `${path}?${s}` : path
}

/** A business that has been suspended is refused with this sentence (403). The whole app then says so. */
export const SUSPENDED_PREFIX = "This business is suspended"

export function isSuspended(e: unknown): boolean {
  return e instanceof ApiError && e.status === 403 && e.detail.startsWith(SUSPENDED_PREFIX)
}

/** Paths whose 401 is an answer to the caller, not "your session ended" (the session screen handles those itself).
 *  The second step of a sign-in is one: "that code did not work" is not a session that ended. */
const OWN_401 = new Set([
  "/auth/login",
  "/auth/me",
  "/auth/logout",
  "/auth/mfa/verify",
  "/auth/mfa/challenge/enrol/begin",
  "/auth/mfa/challenge/enrol/confirm",
])

function failure(res: Response, path: string, data: unknown, fallbackOverride?: string): ApiError {
  const fallback =
    fallbackOverride ??
    (res.status === 401
      ? "Your session has ended. Sign in again."
      : res.status === 429
        ? "Too many requests. Wait a moment and try again."
        : res.status >= 500
          ? "The server hit an error. Nothing was changed that you can rely on; check and retry."
          : `The request failed (${res.status}).`)
  const err = new ApiError(res.status, explain(data, fallback))
  if (typeof window !== "undefined") {
    if (res.status === 401 && !OWN_401.has(path)) window.dispatchEvent(new Event(UNAUTHORIZED_EVENT))
    if (isSuspended(err)) window.dispatchEvent(new CustomEvent(SUSPENDED_EVENT, { detail: err.detail }))
  }
  return err
}

function baseHeaders(method: string): Record<string, string> {
  const headers: Record<string, string> = {}
  if (method !== "GET" && method !== "HEAD") {
    const csrf = csrfToken()
    if (csrf) headers[CSRF_HEADER] = csrf
  }
  return headers
}

async function request<T>(method: string, path: string, body?: unknown, query?: Query): Promise<T> {
  const headers = baseHeaders(method)
  let payload: BodyInit | undefined
  if (body instanceof FormData) payload = body
  else if (body !== undefined) {
    headers["Content-Type"] = "application/json"
    payload = JSON.stringify(body)
  }
  let res: Response
  try {
    res = await fetch(`/api${withQuery(path, query)}`, {
      method,
      headers,
      body: payload,
      cache: "no-store",
      credentials: "same-origin",
    })
  } catch {
    throw new ApiError(0, "Cannot reach the GovBid server. Check that it is running, then try again.")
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
    throw new ApiError(502, "The server's answer could not be read, so nothing is shown. Try again.")
  }
  if (!res.ok) throw failure(res, path, data)
  return data as T
}

export const api = {
  get: <T>(path: string, query?: Query) => request<T>("GET", path, undefined, query),
  post: <T>(path: string, body?: unknown, query?: Query) => request<T>("POST", path, body ?? {}, query),
  put: <T>(path: string, body?: unknown) => request<T>("PUT", path, body ?? {}),
  patch: <T>(path: string, body?: unknown) => request<T>("PATCH", path, body ?? {}),
  delete: <T>(path: string) => request<T>("DELETE", path),
  /** Fetch a file the user is allowed to download, as a blob (the session cookie authorises it, nothing is in the URL). */
  async blob(path: string): Promise<{ blob: Blob; filename: string | null }> {
    let res: Response
    try {
      res = await fetch(`/api${path}`, { headers: baseHeaders("GET"), cache: "no-store", credentials: "same-origin" })
    } catch {
      throw new ApiError(0, "Cannot reach the GovBid server.")
    }
    if (!res.ok) {
      let data: unknown = null
      try {
        data = JSON.parse(await res.text())
      } catch {
        /* a download refusal need not be JSON */
      }
      throw failure(res, path, data, res.status === 401 ? undefined : `The download failed (${res.status}).`)
    }
    const cd = res.headers.get("Content-Disposition") ?? ""
    const m = /filename="?([^";]+)"?/i.exec(cd)
    return { blob: await res.blob(), filename: m ? m[1] : null }
  },
}

/** Save a downloaded blob under a name (used for package files and documents). */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const a = document.createElement("a")
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
