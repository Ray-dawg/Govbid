import type { Label, Severity, Stage, Verdict } from "./types"

// Pure helpers: how things are written on screen. No data lives here.

const CAD = new Intl.NumberFormat("en-CA", { style: "currency", currency: "CAD", maximumFractionDigits: 0 })
const CAD_CENTS = new Intl.NumberFormat("en-CA", { style: "currency", currency: "CAD" })

/** "$1,234" or an honest dash when the tender states no value. Never invents a number. */
export function money(value: number | string | null | undefined, cents = false): string {
  if (value === null || value === undefined || value === "") return "—"
  const n = typeof value === "string" ? Number(value) : value
  if (!Number.isFinite(n)) return "—"
  return (cents ? CAD_CENTS : CAD).format(n)
}

export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return "—"
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return "—"
  return d.toLocaleString("en-CA", {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "UTC",
    timeZoneName: "short",
  })
}

export function fmtDate(iso: string | null | undefined): string {
  if (!iso) return "—"
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return "—"
  return d.toLocaleDateString("en-CA", { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" })
}

/** "3 days 4 h", "23 h 10 min", "12 min": how long, at a glance. Negative durations read as "0 min". */
export function duration(seconds: number): string {
  const minutes = Math.max(Math.floor(seconds / 60), 0)
  const days = Math.floor(minutes / 1440)
  const hours = Math.floor((minutes % 1440) / 60)
  const mins = minutes % 60
  if (days) return `${days} day${days === 1 ? "" : "s"} ${hours} h`
  if (hours) return `${hours} h ${mins} min`
  return `${mins} min`
}

export interface Closing {
  text: string
  hours: number | null
  tone: "none" | "closed" | "urgent" | "soon" | "ok"
}

/** How long until a tender closes, and how worried to look. Same bands as the server's reminders. */
export function closing(iso: string | null | undefined, now: number = Date.now()): Closing {
  if (!iso) return { text: "No closing time", hours: null, tone: "none" }
  const t = new Date(iso).getTime()
  if (Number.isNaN(t)) return { text: "No closing time", hours: null, tone: "none" }
  const hours = (t - now) / 3_600_000
  if (hours <= 0) return { text: "Closed", hours, tone: "closed" }
  const text = `in ${duration((t - now) / 1000)}`
  return { text, hours, tone: hours <= 24 ? "urgent" : hours <= 72 ? "soon" : "ok" }
}

export function ago(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return "—"
  const t = new Date(iso).getTime()
  if (Number.isNaN(t)) return "—"
  const s = (now - t) / 1000
  if (s < 45) return "just now"
  return `${duration(s)} ago`
}

export const STAGE_LABEL: Record<Stage, string> = {
  discovered: "Discovered",
  qualified: "Qualified",
  decomposition: "Requirements",
  drafting: "Drafting",
  review: "Review",
  ready: "Ready to submit",
  submitted: "Submitted",
}

export const LABEL_TEXT: Record<Label, { short: string; long: string }> = {
  DIRECT: { short: "Email", long: "Bid by email to one stated address (the only kind the system can send)" },
  ARIBA: { short: "Ariba", long: "Submitted through SAP Ariba: a person must do it" },
  CONNECT_BRU: { short: "Connect / BRU", long: "Canada Post Connect or a Bid Receiving Unit: a person must do it" },
  OTHER: { short: "Other", long: "Another portal or method: a person must do it" },
  UNKNOWN: { short: "Unknown", long: "How to submit could not be established: a person must read it" },
}

export const VERDICT_TEXT: Record<Verdict, { short: string; long: string }> = {
  NO_BID: { short: "No bid", long: "A hard stop applies: more information will not change it" },
  NEEDS_INPUT: { short: "Needs input", long: "A person must supply or settle something first" },
  PROCEED: { short: "Clear", long: "No hard stop and nothing missing" },
}

export const CHECKPOINT_TEXT: Record<string, { title: string; ask: string }> = {
  qualification: { title: "Go / no-go", ask: "Should we pursue this tender?" },
  compliance: { title: "Draft review", ask: "Is this draft good enough to move to final review?" },
  submission: { title: "Final approval to send", ask: "Approve this exact package to be sent?" },
}

export const SEVERITY_ORDER: Severity[] = ["urgent", "attention", "info"]

/** Tailwind classes per tone. Colour is never the only signal: every use also carries words. */
export const TONE = {
  ok: "text-ok bg-ok/10 border-ok/30",
  warn: "text-warn bg-warn/10 border-warn/30",
  accent: "text-accent bg-accent/10 border-accent/30",
  muted: "text-ink60 bg-ink10 border-ink15",
} as const

export function severityTone(s: Severity): keyof typeof TONE {
  return s === "urgent" ? "warn" : s === "attention" ? "accent" : "muted"
}

export function verdictTone(v: Verdict | null): keyof typeof TONE {
  return v === "PROCEED" ? "ok" : v === "NO_BID" ? "warn" : v === "NEEDS_INPUT" ? "accent" : "muted"
}

export function closingTone(c: Closing): keyof typeof TONE {
  return c.tone === "urgent" || c.tone === "closed" ? "warn" : c.tone === "soon" ? "accent" : "muted"
}

/** "draft_needs_input" -> "draft needs input" */
export function words(code: string): string {
  return code.replace(/_/g, " ")
}

export function bytes(n: number | null | undefined): string {
  if (n === null || n === undefined) return "—"
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}
