"use client"

import { useEffect, useRef, type ReactNode } from "react"
import { Label as FieldLabel } from "@/components/ui/label"
import { cn } from "@/lib/utils"

// Small pieces the bid screen's tabs share. Nothing here talks to the server.

// ---- "something about this bid changed": the page header (stage, counts) listens, tabs announce -----------

const EVENT = "govbid:bid-changed"

/** Tell the bid screen that a write succeeded, so its header (stage, counts) is read again. */
export function announceBidChanged(bidId: string): void {
  if (typeof window === "undefined") return
  window.dispatchEvent(new CustomEvent(EVENT, { detail: { bidId } }))
}

export function useOnBidChanged(bidId: string, fn: () => void): void {
  const ref = useRef(fn)
  useEffect(() => {
    ref.current = fn
  })
  useEffect(() => {
    const on = (e: Event) => {
      const d = (e as CustomEvent<{ bidId: string }>).detail
      if (d?.bidId === bidId) ref.current()
    }
    window.addEventListener(EVENT, on)
    return () => window.removeEventListener(EVENT, on)
  }, [bidId])
}

// ---- display helpers ----------------------------------------------------------------------------------

/** A line of text the server (or a tender) gave us, in a quoted block. It is data: shown, never interpreted. */
export function Quote({ children, source }: { children: ReactNode; source?: ReactNode }) {
  return (
    <figure className="mt-1.5">
      <blockquote className="whitespace-pre-wrap break-words border-l-2 border-ink30 bg-ink10/60 px-3 py-1.5 text-[13px] italic text-ink80">
        {children}
      </blockquote>
      {source && <figcaption className="mt-0.5 text-[11px] text-ink50">{source}</figcaption>}
    </figure>
  )
}

/** Something the server returned as an untyped list entry (a blocker, a conflict): say it in words. */
export function describeItem(x: unknown): string {
  if (x === null || x === undefined) return "—"
  if (typeof x === "string") return x
  if (typeof x === "number" || typeof x === "boolean") return String(x)
  if (typeof x === "object") {
    const o = x as Record<string, unknown>
    const code = typeof o.code === "string" ? o.code.replace(/_/g, " ") : null
    const detail = [o.detail, o.reason, o.message, o.note].find((v) => typeof v === "string") as string | undefined
    if (code && detail) return `${code}: ${detail}`
    if (detail) return detail
    if (code) return code
    return JSON.stringify(x)
  }
  return String(x)
}

export function Bullets({ items, className }: { items: unknown[]; className?: string }) {
  return (
    <ul className={cn("list-disc space-y-0.5 pl-5 text-[13px] text-ink80", className)}>
      {items.map((x, i) => (
        <li key={i} className="break-words">
          {describeItem(x)}
        </li>
      ))}
    </ul>
  )
}

/** A native select with a visible label (the house style used by the opportunities screen). */
export function SelectField({
  id,
  label,
  value,
  onChange,
  options,
  disabled,
}: {
  id: string
  label: string
  value: string
  onChange: (v: string) => void
  options: [string, string][]
  disabled?: boolean
}) {
  return (
    <div className="grid gap-1">
      <FieldLabel htmlFor={id} className="text-xs text-ink60">
        {label}
      </FieldLabel>
      <select
        id={id}
        value={value}
        disabled={disabled}
        onChange={(e) => onChange(e.target.value)}
        className="h-9 rounded-md border border-ink15 bg-ink10 px-2 text-sm text-ink90 outline-none focus-visible:ring-2 focus-visible:ring-accent/50 disabled:opacity-50"
      >
        {options.map(([v, t]) => (
          <option key={v} value={v}>
            {t}
          </option>
        ))}
      </select>
    </div>
  )
}

/** Only http(s) links are made clickable: a tender's own address is data, and "javascript:" is not a link. */
export function safeHref(url: string | null | undefined): string | null {
  if (!url) return null
  try {
    const u = new URL(url)
    return u.protocol === "https:" || u.protocol === "http:" ? u.toString() : null
  } catch {
    return null
  }
}

export function ExternalLink({ href, children }: { href: string | null | undefined; children: ReactNode }) {
  const safe = safeHref(href)
  if (!safe) return <span className="break-all text-ink60">{children}</span>
  return (
    <a href={safe} target="_blank" rel="noopener noreferrer" className="break-all text-accent underline-offset-2 hover:underline">
      {children}
      <span className="sr-only"> (opens in a new tab)</span>
    </a>
  )
}
