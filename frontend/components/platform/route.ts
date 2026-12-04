"use client"

import { useEffect, useState } from "react"

// A tiny hash router for /platform: "#/tenants", "#/usage", "#/support/<tenant id>". It is separate from the
// tenant app's router (lib/router.ts) so the two areas cannot disturb each other.

export const PLATFORM_PAGES = [
  { id: "tenants", label: "Businesses" },
  { id: "usage", label: "Usage" },
  { id: "health", label: "Health" },
  { id: "overlaps", label: "Overlaps" },
  { id: "controls", label: "Controls" },
  { id: "audit", label: "Audit" },
  { id: "ingestion", label: "Ingestion" },
  { id: "support", label: "Support" },
  { id: "security", label: "Security" },
] as const

export type PlatformPage = (typeof PLATFORM_PAGES)[number]["id"]

export interface PlatformRoute {
  page: PlatformPage
  /** the tenant id on a support route */
  arg: string | null
}

export function parsePlatformHash(hash: string): PlatformRoute {
  const parts = hash.replace(/^#\/?/, "").split("/").filter(Boolean)
  const page = PLATFORM_PAGES.find((p) => p.id === parts[0])?.id ?? "tenants"
  const arg = page === "support" && parts[1] ? decodeURIComponent(parts[1]) : null
  return { page, arg }
}

export function platformHref(page: PlatformPage, arg?: string): string {
  return arg ? `#/${page}/${encodeURIComponent(arg)}` : `#/${page}`
}

export function usePlatformRoute(): PlatformRoute {
  const [hash, setHash] = useState("")
  useEffect(() => {
    const read = () => setHash(window.location.hash)
    read()
    window.addEventListener("hashchange", read)
    return () => window.removeEventListener("hashchange", read)
  }, [])
  return parsePlatformHash(hash)
}
