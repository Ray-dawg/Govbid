"use client"

import type { ReactNode } from "react"
import { Icons } from "@/components/icons"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import { TONE } from "@/lib/format"
import type { ApiError } from "@/lib/api"

// Small shared pieces so every screen speaks the same visual language.

export function Pill({
  tone = "muted",
  children,
  title,
  className,
}: {
  tone?: keyof typeof TONE
  children: ReactNode
  title?: string
  className?: string
}) {
  return (
    <span
      title={title}
      className={cn(
        "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium leading-none whitespace-nowrap",
        TONE[tone],
        className,
      )}
    >
      {children}
    </span>
  )
}

export function Panel({
  title,
  aside,
  children,
  className,
  tone,
}: {
  title?: ReactNode
  aside?: ReactNode
  children: ReactNode
  className?: string
  tone?: "warn" | "accent"
}) {
  return (
    <section
      className={cn(
        "rounded-lg border bg-card",
        tone === "warn" ? "border-warn/40" : tone === "accent" ? "border-accent/40" : "border-ink15",
        className,
      )}
    >
      {(title || aside) && (
        <header className="flex items-center justify-between gap-3 border-b border-ink15 px-4 py-2.5">
          <h2 className="text-[13px] font-semibold text-ink95">{title}</h2>
          {aside && <div className="flex items-center gap-2 text-xs text-ink60">{aside}</div>}
        </header>
      )}
      <div className="p-4">{children}</div>
    </section>
  )
}

export function Loading({ label = "Loading" }: { label?: string }) {
  return (
    <div role="status" aria-live="polite" className="flex items-center gap-2 py-8 text-sm text-ink60">
      <span className="inline-block size-3 animate-spin rounded-full border-2 border-ink30 border-t-accent" />
      {label}…
    </div>
  )
}

/** A failure, in the server's own words, with a way to try again. Never replaced by an empty state. */
export function ErrorNote({ error, onRetry, className }: { error: ApiError | Error | string; onRetry?: () => void; className?: string }) {
  const text = typeof error === "string" ? error : error.message
  return (
    <div role="alert" className={cn("flex items-start gap-3 rounded-md border border-warn/40 bg-warn/10 p-3 text-sm text-ink90", className)}>
      <Icons.Alert size={16} className="mt-0.5 shrink-0 text-warn" />
      <div className="flex-1">{text}</div>
      {onRetry && (
        <Button size="sm" variant="outline" onClick={onRetry}>
          Try again
        </Button>
      )}
    </div>
  )
}

export function Note({ tone = "muted", children, className }: { tone?: keyof typeof TONE; children: ReactNode; className?: string }) {
  return <div className={cn("rounded-md border px-3 py-2 text-[13px] leading-relaxed", TONE[tone], className)}>{children}</div>
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-1 px-4 py-10 text-center">
      <div className="text-sm font-medium text-ink90">{title}</div>
      {children && <div className="max-w-md text-[13px] text-ink60">{children}</div>}
    </div>
  )
}

export function KV({ k, children, mono }: { k: string; children: ReactNode; mono?: boolean }) {
  return (
    <div className="flex items-baseline justify-between gap-4 py-1 text-[13px]">
      <dt className="shrink-0 text-ink60">{k}</dt>
      <dd className={cn("text-right text-ink90", mono && "font-mono text-xs")}>{children}</dd>
    </div>
  )
}

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h2 className="text-base font-semibold text-ink95">{title}</h2>
        {subtitle && <p className="mt-0.5 text-[13px] text-ink60">{subtitle}</p>}
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </div>
  )
}

/** Truncate a hash for display; the full value is in the title attribute. */
export function Hash({ value }: { value: string | null | undefined }) {
  if (!value) return <span className="text-ink50">—</span>
  return (
    <span className="font-mono text-[11px] text-ink70" title={value}>
      {value.slice(0, 10)}…
    </span>
  )
}
