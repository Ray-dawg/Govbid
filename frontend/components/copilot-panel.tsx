"use client"

import { useState, useRef, useEffect, useCallback } from "react"
import { Icons } from "./icons"
import { useApp, type AIStrategy } from "@/app/page"
import { getCriticalBids, formatCurrency, type Bid } from "@/lib/data"

interface Message {
  id: string
  role: "user" | "assistant"
  content: string
}

const quickActions = [
  "Compliance Audit",
  "Draft Section",
  "Win Analysis",
  "Deadlines",
  "Strategy Check",
]

export function CopilotPanel({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { bids, aiStrategy, copilotBid, setCopilotBid } = useApp()
  const [messages, setMessages] = useState<Message[]>([
    {
      id: "welcome",
      role: "assistant",
      content: "Hello! I'm your AI Copilot for GovBid AI. I can help you with compliance audits, draft proposal sections, analyze win probabilities, and track deadlines.\n\nTip: Use the bid selector below to focus me on a specific RFP, or configure your AI Strategy in Settings to tell me what kinds of bids to prioritize.",
    },
  ])
  const [input, setInput] = useState("")
  const [isTyping, setIsTyping] = useState(false)
  const [bidPickerOpen, setBidPickerOpen] = useState(false)
  const messagesEndRef = useRef<HTMLDivElement>(null)

  const panelRef = useRef<HTMLElement>(null)

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" })
  }, [messages])

  // Keyboard dismiss
  useEffect(() => {
    if (!open) return
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose()
    }
    document.addEventListener("keydown", handleKeyDown)
    return () => document.removeEventListener("keydown", handleKeyDown)
  }, [open, onClose])

  // Focus panel when opened
  useEffect(() => {
    if (open) panelRef.current?.focus()
  }, [open])

  const activeBids = bids.filter(b => b.stage !== "submitted")

  function getStrategyMatch(bid: Bid, strategy: AIStrategy): { matches: boolean; reasons: string[] } {
    if (!strategy.enabled) return { matches: true, reasons: [] }
    const reasons: string[] = []
    let score = 0
    let checks = 0

    if (strategy.focusTags.length > 0) {
      checks++
      const matchedTags = bid.tags.filter(t => strategy.focusTags.some(ft => t.toLowerCase().includes(ft.toLowerCase())))
      if (matchedTags.length > 0) {
        score++
        reasons.push(`Tags match: ${matchedTags.join(", ")}`)
      }
    }

    if (strategy.focusDepartments.length > 0) {
      checks++
      if (strategy.focusDepartments.includes(bid.department)) {
        score++
        reasons.push(`Department match: ${bid.department}`)
      }
    }

    if (strategy.minValue > 0) {
      checks++
      if (bid.value >= strategy.minValue) {
        score++
        reasons.push(`Value (${formatCurrency(bid.value)}) meets minimum`)
      }
    }

    if (strategy.maxValue > 0) {
      checks++
      if (bid.value <= strategy.maxValue) {
        score++
        reasons.push(`Value within max cap`)
      }
    }

    if (strategy.keywords.length > 0) {
      checks++
      const titleLower = bid.title.toLowerCase()
      const matchedKw = strategy.keywords.filter(kw => titleLower.includes(kw.toLowerCase()))
      if (matchedKw.length > 0) {
        score++
        reasons.push(`Keyword match: ${matchedKw.join(", ")}`)
      }
    }

    if (checks === 0) return { matches: true, reasons: [] }
    return { matches: score > 0, reasons }
  }

  const generateResponse = useCallback((query: string): string => {
    const q = query.toLowerCase()

    // If a bid is focused, provide context-specific responses
    if (copilotBid) {
      const bid = copilotBid

      if (q.includes("compliance") || q.includes("audit")) {
        const pending = bid.documents.filter(d => d.status === "pending")
        const complete = bid.documents.filter(d => d.status === "complete")
        return `**Compliance Audit — ${bid.title}**

Solicitation: ${bid.solicitation}
Stage: ${bid.stage.charAt(0).toUpperCase() + bid.stage.slice(1)} | Priority: ${bid.priority}

**Documents:** ${complete.length}/${bid.documents.length} complete
${pending.length > 0 ? `\n**Pending:**\n${pending.map(d => `- ${d.name}`).join("\n")}` : "\nAll documents complete."}

**Sections:** ${bid.sectionsComplete}/${bid.sectionsTotal} complete

**Recommendation:** ${pending.length > 0 ? `Focus on completing ${pending[0].name} first — it's blocking progress.` : "Documentation is solid. Proceed to next stage review."}`
      }

      if (q.includes("draft") || q.includes("write") || q.includes("section")) {
        const incompleteSections = bid.sectionsTotal - bid.sectionsComplete
        return `**Draft Assistance — ${bid.title}**

This bid has **${incompleteSections} sections remaining** out of ${bid.sectionsTotal}.

**Current stage:** ${bid.stage}
**Classification:** ${bid.classification}
**Method:** ${bid.method}

**AI Analysis:**
${bid.analysis}

I can help draft:
${bid.documents.filter(d => d.status === "pending").map(d => `- ${d.name}`).join("\n") || "- All documents are complete. Focus on review."}

To generate a draft, tell me which section and any specific requirements or evaluation criteria to address.`
      }

      if (q.includes("score") || q.includes("win") || q.includes("probability")) {
        const strategyResult = getStrategyMatch(bid, aiStrategy)
        return `**Win Analysis — ${bid.title}**

**Win Score:** ${bid.score}% ${bid.score >= 80 ? "(Strong)" : bid.score >= 60 ? "(Moderate)" : "(At Risk)"}
**Value:** ${formatCurrency(bid.value)}
**Days to Deadline:** ${bid.daysUntilDeadline}
**Progress:** ${bid.sectionsComplete}/${bid.sectionsTotal} sections

${aiStrategy.enabled ? `**Strategy Alignment:** ${strategyResult.matches ? "Matches your AI Strategy" : "Does NOT match your current AI Strategy"}
${strategyResult.reasons.length > 0 ? strategyResult.reasons.map(r => `- ${r}`).join("\n") : "- No specific criteria matched"}` : ""}

**Analysis:**
${bid.analysis}`
      }

      // Default focused bid response
      return `**Working on: ${bid.title}**

Solicitation: ${bid.solicitation}
Department: ${bid.department} (${bid.buyer})
Value: ${formatCurrency(bid.value)} | Score: ${bid.score}%
Stage: ${bid.stage} | Deadline: ${bid.daysUntilDeadline} days
Progress: ${bid.sectionsComplete}/${bid.sectionsTotal} sections

**Analysis:**
${bid.analysis}

Ask me to:
- **Audit compliance** for this bid
- **Draft a section** of the proposal
- **Analyze win probability**
- **Check strategy alignment**`
    }

    // Strategy check (no focused bid)
    if (q.includes("strategy") || q.includes("recommend") || q.includes("which bid") || q.includes("what should")) {
      if (!aiStrategy.enabled) {
        return `**AI Strategy is not configured.**

Go to **Settings → AI Strategy** to set your preferences:
- Preferred tags (e.g., "PPE", "Cloud", "Cyber")
- Target departments (SSC, DND, PHAC, etc.)
- Value range filters
- Keywords to match

Once configured, I'll automatically evaluate bids against your strategy and recommend which ones to pursue.`
      }

      const results = activeBids.map(bid => ({
        bid,
        ...getStrategyMatch(bid, aiStrategy),
      }))
      const matching = results.filter(r => r.matches)
      const nonMatching = results.filter(r => !r.matches)

      return `**Strategy Evaluation — ${activeBids.length} Active Bids**

**Your Strategy:**
${aiStrategy.focusTags.length > 0 ? `- Tags: ${aiStrategy.focusTags.join(", ")}` : ""}
${aiStrategy.focusDepartments.length > 0 ? `- Departments: ${aiStrategy.focusDepartments.join(", ")}` : ""}
${aiStrategy.minValue > 0 ? `- Min value: ${formatCurrency(aiStrategy.minValue)}` : ""}
${aiStrategy.maxValue > 0 ? `- Max value: ${formatCurrency(aiStrategy.maxValue)}` : ""}
${aiStrategy.keywords.length > 0 ? `- Keywords: ${aiStrategy.keywords.join(", ")}` : ""}

**Matching Bids (${matching.length}):**
${matching.map(r => `- **${r.bid.title}** (${formatCurrency(r.bid.value)}) — ${r.reasons.join("; ")}`).join("\n") || "None"}

**Non-Matching (${nonMatching.length}):**
${nonMatching.map(r => `- ${r.bid.title} (${formatCurrency(r.bid.value)})`).join("\n") || "None"}

**Recommendation:** ${matching.length > 0 ? `Focus resources on the ${matching.length} matching bid${matching.length > 1 ? "s" : ""}. Consider No-Go on non-matching bids unless strategically valuable.` : "No bids match your current strategy. Consider broadening your criteria."}`
    }

    // Non-focused responses (original behavior)
    if (q.includes("compliance") || q.includes("audit")) {
      const completeCount = activeBids.filter(b =>
        b.documents.every(d => d.status === "complete")
      ).length

      return `**Compliance Audit Summary**

I've reviewed all ${activeBids.length} active bids in your pipeline:

- **${completeCount}** bids have complete documentation
- **${activeBids.length - completeCount}** bids have pending documents

**Critical Items:**
${bids.filter(b => b.priority === "CRITICAL" && b.stage !== "submitted")
  .map(b => `- ${b.title}: ${b.documents.filter(d => d.status === "pending").length} pending documents`)
  .join("\n")}

Recommendation: Focus on completing documentation for CRITICAL priority bids first, especially those with deadlines within 14 days.

**Tip:** Select a specific bid above to get a detailed compliance breakdown.`
    }

    if (q.includes("deadline") || q.includes("due")) {
      const criticalBids = getCriticalBids(bids).sort((a, b) => a.daysUntilDeadline - b.daysUntilDeadline)

      if (criticalBids.length === 0) {
        return "Great news! You have no bids with deadlines in the next 14 days."
      }

      return `**Upcoming Deadlines**

${criticalBids.length} bids due within 14 days:

${criticalBids.map(b => `- **${b.title}** (${b.department})\n  ${b.daysUntilDeadline} days remaining — ${formatCurrency(b.value)}\n  Status: ${b.sectionsComplete}/${b.sectionsTotal} sections complete`).join("\n\n")}

**Priority Actions:**
1. ${criticalBids[0]?.title} needs immediate attention
2. Ensure compliance documentation is complete
3. Schedule final reviews with stakeholders`
    }

    if (q.includes("score") || q.includes("win") || q.includes("probability")) {
      const avgScore = Math.round(activeBids.reduce((sum, b) => sum + b.score, 0) / activeBids.length)
      const highScoreBids = activeBids.filter(b => b.score >= 80)
      const lowScoreBids = activeBids.filter(b => b.score < 60)

      return `**Win Probability Analysis**

Pipeline Average: **${avgScore}%**

**High Probability (>=80%):** ${highScoreBids.length} bids
${highScoreBids.map(b => `- ${b.title}: ${b.score}%`).join("\n")}

**At Risk (<60%):** ${lowScoreBids.length} bids
${lowScoreBids.map(b => `- ${b.title}: ${b.score}%`).join("\n")}

**Recommendations:**
- Prioritize high-probability bids for resource allocation
- Review at-risk bids for Go/No-Go decision
- Consider strengthening technical differentiators on mid-range bids`
    }

    if (q.includes("draft") || q.includes("write") || q.includes("section")) {
      return `**Draft Section Process**

To draft a proposal section, I'll need you to **select a bid** first using the dropdown above.

Once a bid is focused, I can generate drafts for:
- Executive Summaries
- Technical Approaches
- Management Plans
- Past Performance narratives
- Compliance matrices

Select a bid and then ask me to draft a section!`
    }

    // Default response
    return `I can help you with:

- **Compliance Audits** — Review documentation status across all bids
- **Deadline Tracking** — See upcoming submission deadlines
- **Win Analysis** — Analyze win probabilities and recommendations
- **Draft Sections** — Generate proposal content (select a bid first)
- **Strategy Check** — Evaluate bids against your AI Strategy preferences

${copilotBid ? `Currently focused on: **${copilotBid.title}**` : "**Tip:** Select a bid above to focus my responses on a specific RFP."}
${aiStrategy.enabled ? `\nAI Strategy is **active** with ${aiStrategy.focusTags.length} tags, ${aiStrategy.focusDepartments.length} departments configured.` : "\n**Tip:** Configure your AI Strategy in Settings to get smart bid recommendations."}`
  }, [bids, copilotBid, aiStrategy])

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    if (!input.trim()) return

    const userMessage: Message = {
      id: `user-${Date.now()}`,
      role: "user",
      content: input,
    }

    setMessages((prev) => [...prev, userMessage])
    setInput("")
    setIsTyping(true)

    setTimeout(() => {
      const response = generateResponse(input)
      const assistantMessage: Message = {
        id: `assistant-${Date.now()}`,
        role: "assistant",
        content: response,
      }
      setMessages((prev) => [...prev, assistantMessage])
      setIsTyping(false)
    }, 800)
  }

  const handleQuickAction = (action: string) => {
    setInput(action)
    // Auto-submit the quick action
    const userMessage: Message = {
      id: `user-${Date.now()}`,
      role: "user",
      content: action,
    }
    setMessages((prev) => [...prev, userMessage])
    setIsTyping(true)
    setTimeout(() => {
      const response = generateResponse(action)
      const assistantMessage: Message = {
        id: `assistant-${Date.now()}`,
        role: "assistant",
        content: response,
      }
      setMessages((prev) => [...prev, assistantMessage])
      setIsTyping(false)
      setInput("")
    }, 800)
  }

  const handleSelectBid = (bid: Bid | null) => {
    setCopilotBid(bid)
    setBidPickerOpen(false)

    if (bid) {
      const strategyResult = getStrategyMatch(bid, aiStrategy)
      const msg: Message = {
        id: `system-${Date.now()}`,
        role: "assistant",
        content: `Now focused on **${bid.title}** (${bid.solicitation})

${formatCurrency(bid.value)} | ${bid.department} | ${bid.daysUntilDeadline} days to deadline
Score: ${bid.score}% | Stage: ${bid.stage} | ${bid.sectionsComplete}/${bid.sectionsTotal} sections

${aiStrategy.enabled ? (strategyResult.matches
  ? `**Strategy Match** — ${strategyResult.reasons.join("; ")}`
  : "**Does not match** your current AI Strategy preferences") : ""}

What would you like to do with this bid?`,
      }
      setMessages(prev => [...prev, msg])
    }
  }

  return (
    <aside
      ref={panelRef}
      role="complementary"
      aria-label="AI Copilot"
      tabIndex={-1}
      className={`
        fixed top-0 right-0 h-full w-[380px] max-w-full bg-ink05 border-l border-ink15 flex flex-col z-50
        transition-transform duration-300 ease-[cubic-bezier(0.4,0,0.2,1)] focus:outline-none
        ${open ? "translate-x-0" : "translate-x-full"}
      `}
    >
      {/* Header */}
      <div className="flex items-center justify-between px-4 py-3 border-b border-ink15">
        <div className="flex items-center gap-2">
          <Icons.Sparkle size={18} className="text-accent" />
          <span className="text-sm font-semibold text-ink90">AI Copilot</span>
          <span className="flex items-center gap-1 px-1.5 py-0.5 bg-ok/15 rounded text-[10px] text-ok font-medium">
            <span className="w-1.5 h-1.5 bg-ok rounded-full" />
            Human-in-the-loop active
          </span>
        </div>
        <button
          onClick={onClose}
          aria-label="Close copilot panel"
          className="p-1 text-ink60 hover:text-ink80 transition-colors"
        >
          <Icons.X size={18} />
        </button>
      </div>

      {/* Bid Focus Selector */}
      <div className="px-4 py-2 border-b border-ink15">
        <div className="relative">
          <button
            onClick={() => setBidPickerOpen(!bidPickerOpen)}
            className={`w-full flex items-center justify-between px-3 py-2 rounded-md border text-sm transition-colors ${
              copilotBid
                ? "bg-accent/10 border-accent/30 text-ink90"
                : "bg-ink10 border-ink15 text-ink60 hover:border-ink30"
            }`}
          >
            <div className="flex items-center gap-2 min-w-0">
              <Icons.Target size={14} className={copilotBid ? "text-accent" : "text-ink50"} />
              {copilotBid ? (
                <span className="truncate">
                  {copilotBid.title}
                </span>
              ) : (
                <span>Select a bid to focus on...</span>
              )}
            </div>
            <div className="flex items-center gap-1 shrink-0">
              {copilotBid && (
                <button
                  onClick={(e) => {
                    e.stopPropagation()
                    setCopilotBid(null)
                    setBidPickerOpen(false)
                  }}
                  className="p-0.5 hover:bg-ink20 rounded"
                >
                  <Icons.X size={12} className="text-ink60" />
                </button>
              )}
              <Icons.ChevronDown size={14} className="text-ink50" />
            </div>
          </button>

          {bidPickerOpen && (
            <div className="absolute top-full left-0 right-0 mt-1 bg-ink05 border border-ink15 rounded-md shadow-lg max-h-[240px] overflow-y-auto z-50">
              {activeBids.map((bid) => {
                const strategyResult = getStrategyMatch(bid, aiStrategy)
                return (
                  <button
                    key={bid.id}
                    onClick={() => handleSelectBid(bid)}
                    className={`w-full text-left px-3 py-2 hover:bg-ink10 transition-colors border-b border-ink10 last:border-0 ${
                      copilotBid?.id === bid.id ? "bg-accent/10" : ""
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <span className="text-sm text-ink90 font-medium truncate pr-2">
                        {bid.title}
                      </span>
                      <span className={`shrink-0 text-[10px] font-medium px-1.5 py-0.5 rounded ${
                        bid.priority === "CRITICAL" ? "bg-warn/15 text-warn" :
                        bid.priority === "HIGH" ? "bg-accent/15 text-accent" :
                        "bg-ink15 text-ink60"
                      }`}>
                        {bid.priority}
                      </span>
                    </div>
                    <div className="flex items-center gap-2 mt-0.5">
                      <span className="text-[11px] text-ink50">{bid.department}</span>
                      <span className="text-[11px] text-ink50">{formatCurrency(bid.value)}</span>
                      <span className="text-[11px] text-ink50">{bid.daysUntilDeadline}d</span>
                      {aiStrategy.enabled && strategyResult.matches && (
                        <span className="text-[10px] text-ok font-medium">Strategy Match</span>
                      )}
                    </div>
                  </button>
                )
              })}
            </div>
          )}
        </div>
        {aiStrategy.enabled && (
          <div className="flex items-center gap-1.5 mt-1.5">
            <Icons.Filter size={10} className="text-accent" />
            <span className="text-[10px] text-ink50">
              Strategy active: {[
                aiStrategy.focusTags.length > 0 && `${aiStrategy.focusTags.join(", ")}`,
                aiStrategy.focusDepartments.length > 0 && `${aiStrategy.focusDepartments.length} depts`,
                aiStrategy.minValue > 0 && `min ${formatCurrency(aiStrategy.minValue)}`,
              ].filter(Boolean).join(" · ") || "configured"}
            </span>
          </div>
        )}
      </div>

      {/* Quick Actions */}
      <div className="flex gap-2 px-4 py-3 border-b border-ink15 overflow-x-auto">
        {quickActions.map((action) => (
          <button
            key={action}
            onClick={() => handleQuickAction(action)}
            className="px-2.5 py-1.5 bg-ink10 text-ink70 text-xs font-medium rounded hover:bg-ink15 hover:text-ink80 transition-colors whitespace-nowrap"
          >
            {action}
          </button>
        ))}
      </div>

      {/* Messages */}
      <div className="flex-1 overflow-y-auto p-4 flex flex-col gap-3">
        {messages.map((message) => (
          <div
            key={message.id}
            className={`flex ${message.role === "user" ? "justify-end" : "justify-start"}`}
          >
            <div
              className={`max-w-[85%] px-3 py-2 rounded-lg text-sm ${
                message.role === "user"
                  ? "bg-accent/20 text-ink90"
                  : "bg-ink10 border border-ink15 text-ink80"
              }`}
            >
              {message.role === "assistant" && (
                <div className="flex items-center gap-1.5 mb-2">
                  <Icons.Sparkle size={12} className="text-accent" />
                  <span className="text-[10px] text-ink60 font-medium">Copilot</span>
                </div>
              )}
              <div className="whitespace-pre-wrap leading-relaxed">
                {formatMarkdown(message.content)}
              </div>
            </div>
          </div>
        ))}

        {isTyping && (
          <div className="flex justify-start">
            <div className="px-3 py-2 bg-ink10 border border-ink15 rounded-lg">
              <div className="flex items-center gap-1.5">
                <span className="text-xs text-ink60">Processing</span>
                <span className="flex gap-1">
                  <span className="w-1.5 h-1.5 bg-accent rounded-full animate-pulse" />
                  <span className="w-1.5 h-1.5 bg-accent rounded-full animate-pulse delay-150" />
                  <span className="w-1.5 h-1.5 bg-accent rounded-full animate-pulse delay-300" />
                </span>
              </div>
            </div>
          </div>
        )}

        <div ref={messagesEndRef} />
      </div>

      {/* Input */}
      <div className="p-4 border-t border-ink15">
        <form onSubmit={handleSubmit} className="flex gap-2">
          <input
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={copilotBid ? `Ask about ${copilotBid.title}...` : "Ask about bids, compliance, deadlines..."}
            className="flex-1 px-3 py-2 bg-ink10 border border-ink15 rounded-md text-sm text-ink90 placeholder:text-ink50 focus:outline-none focus:border-accent"
          />
          <button
            type="submit"
            disabled={!input.trim() || isTyping}
            className="flex items-center justify-center w-9 h-9 bg-accent text-white rounded-md hover:bg-accent/90 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
          >
            <Icons.Send size={16} />
          </button>
        </form>
        <p className="mt-2 text-[10px] text-ink50 text-center">
          All outputs require human approval before submission
        </p>
      </div>
    </aside>
  )
}

function formatMarkdown(text: string): React.ReactNode {
  const parts = text.split(/(\*\*.*?\*\*)/g)
  return parts.map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**")) {
      return (
        <strong key={i} className="font-semibold text-ink90">
          {part.slice(2, -2)}
        </strong>
      )
    }
    return part
  })
}
