"use client"

import { useEffect, useRef, useState } from "react"
import { Icons } from "@/components/icons"
import { Pill } from "@/components/kit"
import { Button } from "@/components/ui/button"
import { Label as FieldLabel } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { api, ApiError } from "@/lib/api"
import { hrefFor } from "@/lib/router"
import { useQuery } from "@/lib/use-api"
import type { OpportunityList } from "@/lib/types"
import { useRole, VIEWER_REASON } from "@/lib/session"

// A slide-over chat with the copilot. In code the copilot is READ-ONLY: it cannot approve, write, send or
// change anything. Its replies are the model's words, shown as plain text and labelled as such: they are not
// verified facts and nothing in them is clickable or rendered as markup. The conversation lives in this
// component's state only; closing the panel keeps it, reloading the page clears it, and nothing is stored.

interface Msg {
  id: number
  role: "user" | "assistant" | "system"
  text: string
  /** the bid the question was about, shown on the user's message */
  about?: string | null
  tokens?: number
  /** a question that got no answer: not sent back to the model as history */
  failed?: boolean
  /** show a link to Controls under a system note */
  controlsLink?: boolean
}

const MAX_HISTORY = 40
// The statuses where the answer is "the system is not set up or allowed to answer", and Controls is where to look.
const CONTROLS_STATUSES = new Set([409, 429, 503])

function Paragraphs({ text }: { text: string }) {
  // Plain paragraphs only. React escapes the text; nothing here is ever interpreted as HTML or markdown.
  const parts = text.split(/\n{2,}/).filter((p) => p.trim())
  return (
    <>
      {parts.map((p, i) => (
        <p key={i} className="whitespace-pre-wrap break-words [&:not(:first-child)]:mt-2">
          {p}
        </p>
      ))}
    </>
  )
}

export function CopilotPanel({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [messages, setMessages] = useState<Msg[]>([])
  const [text, setText] = useState("")
  const [bidId, setBidId] = useState("")
  const [busy, setBusy] = useState(false)
  const { canWork } = useRole()
  const [everOpened, setEverOpened] = useState(false)
  const nextId = useRef(1)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const endRef = useRef<HTMLDivElement>(null)
  const returnFocus = useRef<HTMLElement | null>(null)

  // Only ask for the bids once the panel has been opened.
  const bids = useQuery(() => api.get<OpportunityList>("/opportunities", { limit: 50 }), [], { enabled: everOpened })

  // On open: remember where focus was, then move it into the panel. On close: give focus back.
  useEffect(() => {
    if (!open) return
    setEverOpened(true)
    returnFocus.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const t = setTimeout(() => inputRef.current?.focus(), 0)
    return () => {
      clearTimeout(t)
      returnFocus.current?.focus?.()
    }
  }, [open])

  // Escape closes it.
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !e.defaultPrevented) onClose()
    }
    document.addEventListener("keydown", onKey)
    return () => document.removeEventListener("keydown", onKey)
  }, [open, onClose])

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: "end" })
  }, [messages, busy])

  if (!open) return null

  const options = bids.data?.opportunities ?? []
  const focused = options.find((o) => o.id === bidId)

  const push = (m: Omit<Msg, "id">) => {
    const id = nextId.current++
    setMessages((cur) => [...cur, { ...m, id }])
    return id
  }

  const send = async () => {
    const message = text.trim()
    if (!message || busy || !canWork) return
    const about = bidId ? (focused ? focused.title : "the selected bid") : null
    // Earlier turns that were answered, newest last. System notes and unanswered questions are not history.
    const history = messages
      .filter((m) => (m.role === "user" || m.role === "assistant") && !m.failed)
      .slice(-MAX_HISTORY)
      .map((m) => ({ role: m.role, content: m.text }))
    const askedId = push({ role: "user", text: message, about })
    setText("")
    setBusy(true)
    try {
      const r = await api.post<{ response: string; tokens_used: number }>("/copilot/chat", { message, rfp_id: bidId, history })
      push({ role: "assistant", text: typeof r.response === "string" ? r.response : "", tokens: r.tokens_used })
    } catch (e) {
      const err = e instanceof ApiError ? e : new ApiError(0, e instanceof Error ? e.message : "Something went wrong.")
      setMessages((cur) => cur.map((m) => (m.id === askedId ? { ...m, failed: true } : m)))
      push({ role: "system", text: err.detail, controlsLink: CONTROLS_STATUSES.has(err.status) })
      setText((cur) => cur || message) // give the question back so it can be sent again
    } finally {
      setBusy(false)
      inputRef.current?.focus()
    }
  }

  return (
    <aside
      role="complementary"
      aria-label="GovBid copilot"
      className="animate-in slide-in-from-right fixed inset-y-0 right-0 z-40 flex w-full flex-col border-l border-ink15 bg-card shadow-xl duration-200 sm:w-[26rem]"
    >
      <header className="flex items-center justify-between gap-2 border-b border-ink15 px-4 py-3">
        <div className="flex items-center gap-2">
          <Icons.Sparkle size={16} className="text-accent" />
          <h2 className="text-sm font-semibold text-ink95">Copilot</h2>
        </div>
        <div className="flex items-center gap-1">
          {messages.length > 0 && (
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => setMessages([])}>
              Clear
            </Button>
          )}
          <Button size="icon" variant="ghost" onClick={onClose} aria-label="Close the copilot (Escape)">
            <Icons.X size={16} />
          </Button>
        </div>
      </header>

      <div className="border-b border-ink15 px-4 py-2.5">
        <p className="text-xs text-ink60">
          The copilot is read-only: it cannot approve, write, send or change anything. Its replies are the model&apos;s own
          words, not verified facts. This conversation is kept only while this page stays open.
        </p>
        <div className="mt-2 grid gap-1">
          <FieldLabel htmlFor="copilot-bid" className="text-xs text-ink60">
            Focus on a bid (optional)
          </FieldLabel>
          <select
            id="copilot-bid"
            value={bidId}
            onChange={(e) => setBidId(e.target.value)}
            className="h-9 rounded-md border border-ink15 bg-ink10 px-2 text-sm text-ink90 outline-none focus-visible:ring-2 focus-visible:ring-accent/50"
          >
            <option value="">No focus: ask in general</option>
            {options.map((o) => (
              <option key={o.id} value={o.id}>
                {o.title}
                {o.solicitation_number ? ` (${o.solicitation_number})` : ""}
              </option>
            ))}
          </select>
          {bids.error && <span className="text-xs text-warn">The list of bids could not be loaded: {bids.error.message}</span>}
          {bids.data && bids.data.total > options.length && (
            <span className="text-xs text-ink50">Showing the first {options.length} of {bids.data.total} bids.</span>
          )}
        </div>
      </div>

      <div role="log" aria-label="Conversation" aria-live="polite" className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 py-3">
        {messages.length === 0 && (
          <p className="text-[13px] text-ink50">
            Ask about a bid, a requirement or a deadline. Nothing has been asked yet.
          </p>
        )}
        {messages.map((m) =>
          m.role === "user" ? (
            <div key={m.id} className="ml-8">
              <div className="rounded-lg bg-accent/10 px-3 py-2 text-[13px] text-ink95">
                <Paragraphs text={m.text} />
              </div>
              <div className="mt-0.5 text-right text-[11px] text-ink50">
                You{m.about ? ` · about ${m.about}` : ""}
                {m.failed ? " · not answered" : ""}
              </div>
            </div>
          ) : m.role === "assistant" ? (
            <div key={m.id} className="mr-4">
              <div className="rounded-lg border border-dashed border-ink30 px-3 py-2 text-[13px] text-ink90">
                {m.text.trim() ? <Paragraphs text={m.text} /> : <p className="text-ink60">The model returned no text.</p>}
              </div>
              <div className="mt-0.5 flex items-center gap-2 text-[11px] text-ink50">
                <Pill>Model&apos;s reply</Pill>
                <span>not verified{typeof m.tokens === "number" ? ` · ${m.tokens.toLocaleString("en-CA")} tokens` : ""}</span>
              </div>
            </div>
          ) : (
            <div key={m.id} role="note" className="rounded-md border border-warn/40 bg-warn/10 px-3 py-2 text-[13px] text-ink90">
              <div className="mb-0.5 text-[11px] font-medium uppercase tracking-wide text-ink60">System</div>
              <Paragraphs text={m.text} />
              {m.controlsLink && (
                <a href={hrefFor("settings")} className="mt-1 inline-block text-accent hover:underline">
                  Open Controls (kill switch, budgets)
                </a>
              )}
            </div>
          ),
        )}
        {busy && (
          <div role="status" className="flex items-center gap-2 text-xs text-ink60">
            <span className="inline-block size-3 animate-spin rounded-full border-2 border-ink30 border-t-accent" />
            Waiting for the model…
          </div>
        )}
        <div ref={endRef} />
      </div>

      <form
        className="border-t border-ink15 p-3"
        onSubmit={(e) => {
          e.preventDefault()
          void send()
        }}
      >
        <FieldLabel htmlFor="copilot-input" className="sr-only">
          Your question for the copilot
        </FieldLabel>
        <Textarea
          id="copilot-input"
          ref={inputRef}
          rows={3}
          maxLength={8000}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault()
              void send()
            }
          }}
          disabled={!canWork}
          placeholder={canWork ? (focused ? `Ask about ${focused.title}` : "Ask a question") : VIEWER_REASON}
        />
        <div className="mt-2 flex items-center justify-between gap-2">
          <span className="text-[11px] text-ink50">Enter sends, Shift+Enter adds a line</span>
          <Button type="submit" size="sm" disabled={busy || !canWork || !text.trim()} title={canWork ? undefined : VIEWER_REASON}>
            {busy ? "Waiting…" : "Send"}
          </Button>
        </div>
      </form>
    </aside>
  )
}
