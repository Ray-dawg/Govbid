"use client"

import { useCallback, useEffect, useState } from "react"

// A tiny hash router: every screen has an address (#/queue, #/bids/<id>/draft, ...) so the browser's back
// button works, a screen can be bookmarked or shared, and nothing needs server-side routing.

export type PageId =
  | "overview"
  | "pipeline"
  | "opportunities"
  | "queue"
  | "bid"
  | "knowledge"
  | "notifications"
  | "activity"
  | "settings"

export interface Route {
  page: PageId
  /** path segments after the page, e.g. ["<bid id>", "draft"] */
  segments: string[]
  query: URLSearchParams
}

const PAGES: PageId[] = [
  "overview",
  "pipeline",
  "opportunities",
  "queue",
  "knowledge",
  "notifications",
  "activity",
  "settings",
]

/** decodeURIComponent throws on a malformed escape; an address someone typed must never take the app down. */
function safeDecode(part: string): string {
  try {
    return decodeURIComponent(part)
  } catch {
    return part
  }
}

export function parseHash(hash: string): Route {
  const raw = hash.replace(/^#\/?/, "")
  const [pathPart, queryPart = ""] = raw.split("?")
  const parts = pathPart.split("/").filter(Boolean).map(safeDecode)
  const first = parts[0] ?? "overview"
  let page: PageId = "overview"
  let segments = parts.slice(1)
  if (first === "bids") {
    page = "bid"
  } else if ((PAGES as string[]).includes(first)) {
    page = first as PageId
  } else {
    segments = []
  }
  return { page, segments, query: new URLSearchParams(queryPart) }
}

export function hrefFor(page: PageId, segments: string[] = [], query?: Record<string, string | undefined>): string {
  const base = page === "bid" ? "bids" : page
  const path = [base, ...segments].map(encodeURIComponent).join("/")
  const q = query
    ? Object.entries(query)
        .filter(([, v]) => v)
        .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v as string)}`)
        .join("&")
    : ""
  return `#/${path}${q ? `?${q}` : ""}`
}

export function bidHref(id: string, tab?: string): string {
  return hrefFor("bid", tab ? [id, tab] : [id])
}

export function navigate(href: string): void {
  if (typeof window === "undefined") return
  if (window.location.hash === href) window.dispatchEvent(new HashChangeEvent("hashchange"))
  else window.location.hash = href
}

export function useRoute(): Route {
  const read = () => (typeof window === "undefined" ? parseHash("") : parseHash(window.location.hash))
  const [route, setRoute] = useState<Route>(() => parseHash(""))
  useEffect(() => {
    setRoute(read())
    const on = () => setRoute(read())
    window.addEventListener("hashchange", on)
    return () => window.removeEventListener("hashchange", on)
  }, [])
  return route
}

/** Change just the query string of the current screen (filters), keeping the address bookmarkable. */
export function useQueryParams(): [URLSearchParams, (changes: Record<string, string | undefined>) => void] {
  const route = useRoute()
  const set = useCallback(
    (changes: Record<string, string | undefined>) => {
      const current = parseHash(window.location.hash)
      const q = new URLSearchParams(current.query)
      for (const [k, v] of Object.entries(changes)) {
        if (v === undefined || v === "") q.delete(k)
        else q.set(k, v)
      }
      const base = hrefFor(current.page, current.segments)
      const qs = q.toString()
      window.history.replaceState(null, "", `${base}${qs ? `?${qs}` : ""}`)
      window.dispatchEvent(new HashChangeEvent("hashchange"))
    },
    [],
  )
  return [route.query, set]
}

/**
 * Ask before leaving while there is unsaved work. The browser's own "leave this page?" prompt does not fire when
 * only the #address changes (every in-app link and tab), so this watches the address: if the person says stay,
 * the address is put back and the screen they are on keeps its unsaved text. It also covers closing the tab.
 */
export function useUnsavedGuard(dirty: boolean, message = "You have unsaved changes. Leave without saving them?"): void {
  useEffect(() => {
    if (!dirty) return
    let last = window.location.hash
    const onChange = () => {
      const now = window.location.hash
      if (now === last) return
      if (window.confirm(message)) {
        last = now
        return
      }
      window.history.replaceState(null, "", last || "#/")
      window.dispatchEvent(new HashChangeEvent("hashchange"))
    }
    const onUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault()
      e.returnValue = ""
    }
    window.addEventListener("hashchange", onChange)
    window.addEventListener("beforeunload", onUnload)
    return () => {
      window.removeEventListener("hashchange", onChange)
      window.removeEventListener("beforeunload", onUnload)
    }
  }, [dirty, message])
}
