// The one place the web app talks to the backend.
//
//  * Same-origin: requests go to /api/... and Next rewrites them to the API (next.config.mjs), so there is no
//    cross-origin traffic and no CORS to configure.
//  * The session token is kept in sessionStorage: it survives a reload of the tab but not closing it, and
//    it is never written to localStorage. (OPEN_QUESTIONS 85 explains the trade-off.)
//  * Errors are honest. A failed request is an ApiError carrying the server's own explanation; nothing here
//    turns a failure into an empty result.

const TOKEN_KEY = "govbid.session"
export const UNAUTHORIZED_EVENT = "govbid:unauthorized"

export function getToken(): string | null {
  if (typeof window === "undefined") return null
  try {
    return window.sessionStorage.getItem(TOKEN_KEY)
  } catch {
    return null
  }
}

export function setToken(token: string | null): void {
  if (typeof window === "undefined") return
  try {
    if (token) window.sessionStorage.setItem(TOKEN_KEY, token)
    else window.sessionStorage.removeItem(TOKEN_KEY)
  } catch {
    /* storage unavailable: the session then lasts until reload, which is the safe direction */
  }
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

async function request<T>(method: string, path: string, body?: unknown, query?: Query): Promise<T> {
  const headers: Record<string, string> = {}
  const token = getToken()
  if (token) headers.Authorization = `Bearer ${token}`
  let payload: BodyInit | undefined
  if (body instanceof FormData) payload = body
  else if (body !== undefined) {
    headers["Content-Type"] = "application/json"
    payload = JSON.stringify(body)
  }
  let res: Response
  try {
    res = await fetch(`/api${withQuery(path, query)}`, { method, headers, body: payload, cache: "no-store" })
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
  if (!res.ok) {
    if (res.status === 401 && path !== "/auth/login") {
      setToken(null)
      if (typeof window !== "undefined") window.dispatchEvent(new Event(UNAUTHORIZED_EVENT))
    }
    const fallback =
      res.status === 401
        ? "Your session has ended. Sign in again."
        : res.status === 429
          ? "Too many requests. Wait a moment and try again."
          : res.status >= 500
            ? "The server hit an error. Nothing was changed that you can rely on; check and retry."
            : `The request failed (${res.status}).`
    throw new ApiError(res.status, explain(data, fallback))
  }
  return data as T
}

export const api = {
  get: <T>(path: string, query?: Query) => request<T>("GET", path, undefined, query),
  post: <T>(path: string, body?: unknown, query?: Query) => request<T>("POST", path, body ?? {}, query),
  put: <T>(path: string, body?: unknown) => request<T>("PUT", path, body ?? {}),
  /** Fetch a file the user is allowed to download, as a blob (the token goes in the header, not the URL). */
  async blob(path: string): Promise<{ blob: Blob; filename: string | null }> {
    const token = getToken()
    let res: Response
    try {
      res = await fetch(`/api${path}`, { headers: token ? { Authorization: `Bearer ${token}` } : {}, cache: "no-store" })
    } catch {
      throw new ApiError(0, "Cannot reach the GovBid server.")
    }
    if (!res.ok) {
      if (res.status === 401) {
        setToken(null)
        window.dispatchEvent(new Event(UNAUTHORIZED_EVENT))
      }
      throw new ApiError(res.status, res.status === 401 ? "Your session has ended. Sign in again." : `The download failed (${res.status}).`)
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
