"use client"

import { useMemo, type ReactNode, type SelectHTMLAttributes } from "react"
import { ErrorNote, Loading } from "@/components/kit"
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { cn } from "@/lib/utils"
import type { PlatformError, Tenant } from "@/lib/platform-api"
import { usePlatformQuery, type PlatformQuery } from "./hooks"
import { platformApi } from "@/lib/platform-api"

/**
 * A confirmation that says exactly what will happen. It stays open while the server works and when the server
 * refuses (the refusal is shown here, verbatim); the caller closes it after success.
 */
export function PlatformConfirm({
  open,
  onOpenChange,
  title,
  description,
  children,
  confirmLabel,
  busyLabel = "Working…",
  busy,
  error,
  onConfirm,
  confirmDisabled,
  danger,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  description: ReactNode
  children?: ReactNode
  confirmLabel: string
  busyLabel?: string
  busy: boolean
  error: PlatformError | null
  onConfirm: () => void
  confirmDisabled?: boolean
  danger?: boolean
}) {
  return (
    <AlertDialog open={open} onOpenChange={(o) => (busy ? undefined : onOpenChange(o))}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription asChild>
            <div className="space-y-2 text-[13px] leading-relaxed text-ink80">{description}</div>
          </AlertDialogDescription>
        </AlertDialogHeader>
        {children}
        {error && <ErrorNote error={error} />}
        <AlertDialogFooter>
          <AlertDialogCancel disabled={busy}>Cancel</AlertDialogCancel>
          <AlertDialogAction
            disabled={busy || confirmDisabled}
            className={cn(danger && "bg-warn text-white hover:bg-warn/90")}
            onClick={(e) => {
              e.preventDefault() // keep the dialog open until the server has answered
              onConfirm()
            }}
          >
            {busy ? busyLabel : confirmLabel}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

/** A native select with the app's field styling (native keeps it keyboard- and screen-reader-friendly). */
export function SelectField({ className, ...props }: SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <select
      {...props}
      className={cn(
        "h-9 rounded-md border border-ink15 bg-ink05 px-2 text-sm text-ink90 outline-none focus-visible:ring-2 focus-visible:ring-accent disabled:opacity-50",
        className,
      )}
    />
  )
}

/** The list of businesses, plus a way to turn an id into a name. If the list fails, ids are shown as they are. */
export function useTenants(): PlatformQuery<{ tenants: Tenant[] }> & { nameOf: (id: string | null | undefined) => string } {
  const q = usePlatformQuery(() => platformApi.listTenants(), [])
  const map = useMemo(() => new Map((q.data?.tenants ?? []).map((t) => [t.id, t.name])), [q.data])
  const nameOf = (id: string | null | undefined) => (id ? (map.get(id) ?? `Unknown business (${id})`) : "Platform (no business)")
  return { ...q, nameOf }
}

/** Wait for a query: loading, then its error, then the content. A failure is never shown as "nothing here". */
export function Await<T>({
  query,
  label,
  children,
}: {
  query: PlatformQuery<T>
  label: string
  children: (data: T) => ReactNode
}) {
  if (query.loading) return <Loading label={label} />
  if (query.data === null) {
    return query.error ? <ErrorNote error={query.error} onRetry={() => void query.reload()} /> : null
  }
  return (
    <>
      {query.error && <ErrorNote className="mb-3" error={query.error} onRetry={() => void query.reload()} />}
      {children(query.data)}
    </>
  )
}

export function Th({ children, right }: { children: ReactNode; right?: boolean }) {
  return (
    <th scope="col" className={cn("px-3 py-2 text-xs font-medium text-ink60", right ? "text-right" : "text-left")}>
      {children}
    </th>
  )
}

export function Td({ children, right, mono, className }: { children: ReactNode; right?: boolean; mono?: boolean; className?: string }) {
  return <td className={cn("px-3 py-2 align-top text-[13px] text-ink90", right && "text-right tabular-nums", mono && "font-mono text-xs", className)}>{children}</td>
}

export function TableWrap({ children, caption }: { children: ReactNode; caption: string }) {
  return (
    <div className="overflow-x-auto rounded-lg border border-ink15 bg-card">
      <table className="w-full min-w-[640px] border-collapse">
        <caption className="sr-only">{caption}</caption>
        {children}
      </table>
    </div>
  )
}

const MAX_CELL = 160

function cell(v: unknown): string {
  if (v === null || v === undefined || v === "") return "—"
  const s = typeof v === "object" ? JSON.stringify(v) : String(v)
  return s.length > MAX_CELL ? `${s.slice(0, MAX_CELL)}…` : s
}

function humanize(key: string): string {
  return key.replace(/_/g, " ")
}

/** Rows whose fields are the server's: shown as they are, read-only, as a plain table (no invented columns). */
export function DataTable({ rows, caption, maxColumns = 8 }: { rows: Record<string, unknown>[]; caption: string; maxColumns?: number }) {
  const columns = useMemo(() => {
    const seen: string[] = []
    for (const r of rows) for (const k of Object.keys(r)) if (!seen.includes(k)) seen.push(k)
    return seen.slice(0, maxColumns)
  }, [rows, maxColumns])
  return (
    <TableWrap caption={caption}>
      <thead className="border-b border-ink15 bg-ink05">
        <tr>
          {columns.map((c) => (
            <Th key={c}>{humanize(c)}</Th>
          ))}
        </tr>
      </thead>
      <tbody className="divide-y divide-ink15">
        {rows.map((r, i) => (
          <tr key={i}>
            {columns.map((c) => (
              <Td key={c} className="break-words">
                {cell(r[c])}
              </Td>
            ))}
          </tr>
        ))}
      </tbody>
    </TableWrap>
  )
}

export function fmtInt(n: number | null | undefined): string {
  return typeof n === "number" && Number.isFinite(n) ? n.toLocaleString("en-CA") : "—"
}

/** US dollars with enough precision for small per-call amounts. */
export function fmtUsd(v: number | string | null | undefined): string {
  if (v === null || v === undefined || v === "") return "—"
  const n = typeof v === "string" ? Number(v) : v
  if (!Number.isFinite(n)) return "—"
  return n.toLocaleString("en-US", { style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: 4 })
}
