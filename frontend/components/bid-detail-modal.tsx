"use client"

import { useState, useEffect, useRef, useCallback } from "react"
import { Icons } from "./icons"
import { formatCurrency, getPriorityColor, type Bid } from "@/lib/data"

interface BidDetailModalProps {
  bid: Bid
  onClose: () => void
}

type Tab = "overview" | "activity" | "documents"

export function BidDetailModal({ bid, onClose }: BidDetailModalProps) {
  const [activeTab, setActiveTab] = useState<Tab>("overview")
  const modalRef = useRef<HTMLDivElement>(null)
  const previousFocusRef = useRef<HTMLElement | null>(null)

  const scoreColor = bid.score >= 80 ? "text-ok" : bid.score >= 60 ? "text-accent" : "text-warn"
  const isUrgent = bid.daysUntilDeadline > 0 && bid.daysUntilDeadline <= 14

  // Focus trap and keyboard handling
  useEffect(() => {
    previousFocusRef.current = document.activeElement as HTMLElement
    modalRef.current?.focus()

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        onClose()
        return
      }
      if (e.key === "Tab" && modalRef.current) {
        const focusable = modalRef.current.querySelectorAll<HTMLElement>(
          'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'
        )
        const first = focusable[0]
        const last = focusable[focusable.length - 1]
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault()
          last?.focus()
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault()
          first?.focus()
        }
      }
    }

    document.addEventListener("keydown", handleKeyDown)
    return () => {
      document.removeEventListener("keydown", handleKeyDown)
      previousFocusRef.current?.focus()
    }
  }, [onClose])

  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center">
      {/* Backdrop */}
      <div
        className="absolute inset-0 bg-ink00/80 backdrop-blur-sm"
        onClick={onClose}
        role="presentation"
      />

      {/* Modal */}
      <div
        ref={modalRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="bid-modal-title"
        tabIndex={-1}
        className="relative w-full max-w-3xl max-h-[85vh] mx-4 md:mx-0 bg-card border border-ink15 rounded-lg shadow-2xl flex flex-col overflow-hidden focus:outline-none"
      >
        {/* Header */}
        <div className="flex items-start justify-between p-5 border-b border-ink15">
          <div className="flex-1">
            <div className="flex items-center gap-3 mb-2">
              <span className="font-mono text-xs text-ink50">{bid.solicitation}</span>
              {bid.agent && (
                <span className="flex items-center gap-1 px-2 py-0.5 bg-accent/15 rounded text-[10px] text-accent font-medium">
                  <Icons.Bot size={10} />
                  {bid.agent}
                </span>
              )}
              <span className={`text-[10px] font-semibold ${getPriorityColor(bid.priority)}`}>
                {bid.priority}
              </span>
            </div>
            <h2 id="bid-modal-title" className="text-lg font-semibold text-ink95">{bid.title}</h2>
            <div className="flex items-center gap-3 mt-2">
              <span className="text-sm text-ink70">{bid.buyer}</span>
              {bid.assigneeInitials && (
                <div className="flex items-center gap-1.5">
                  <div className="w-5 h-5 bg-ink20 rounded-full flex items-center justify-center">
                    <span className="text-[9px] font-medium text-ink80">{bid.assigneeInitials}</span>
                  </div>
                  <span className="text-xs text-ink60">{bid.assignee}</span>
                </div>
              )}
            </div>
          </div>
          <button
            onClick={onClose}
            aria-label="Close bid details"
            className="p-1.5 text-ink60 hover:text-ink80 hover:bg-ink10 rounded transition-colors"
          >
            <Icons.X size={18} />
          </button>
        </div>

        {/* Tabs */}
        <div className="flex border-b border-ink15" role="tablist" aria-label="Bid details">
          {(["overview", "activity", "documents"] as Tab[]).map((tab) => (
            <button
              key={tab}
              role="tab"
              aria-selected={activeTab === tab}
              aria-controls={`tabpanel-${tab}`}
              onClick={() => setActiveTab(tab)}
              className={`px-5 py-3 text-sm font-medium transition-colors ${
                activeTab === tab
                  ? "text-accent border-b-2 border-accent"
                  : "text-ink60 hover:text-ink80"
              }`}
            >
              {tab.charAt(0).toUpperCase() + tab.slice(1)}
            </button>
          ))}
        </div>

        {/* Content */}
        <div className="flex-1 overflow-y-auto p-5" role="tabpanel" id={`tabpanel-${activeTab}`}>
          {activeTab === "overview" && (
            <OverviewTab bid={bid} scoreColor={scoreColor} isUrgent={isUrgent} />
          )}
          {activeTab === "activity" && <ActivityTab bid={bid} />}
          {activeTab === "documents" && <DocumentsTab bid={bid} />}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-end gap-3 px-5 py-4 border-t border-ink15 bg-ink05">
          <button disabled className="px-4 py-2 bg-ink10 text-ink80 text-sm font-medium rounded-md hover:bg-ink15 transition-colors disabled:opacity-50 disabled:cursor-not-allowed" title="Coming soon">
            Edit Proposal
          </button>
          <button disabled className="flex items-center gap-2 px-4 py-2 bg-accent/15 text-accent text-sm font-medium rounded-md hover:bg-accent/25 transition-colors disabled:opacity-50 disabled:cursor-not-allowed" title="Coming soon">
            <Icons.Sparkle size={14} />
            AI Draft Next
          </button>
          <button disabled className="px-4 py-2 bg-ok/15 text-ok text-sm font-medium rounded-md hover:bg-ok/25 transition-colors disabled:opacity-50 disabled:cursor-not-allowed" title="Coming soon">
            Approve
          </button>
        </div>
      </div>
    </div>
  )
}

function OverviewTab({ bid, scoreColor, isUrgent }: { bid: Bid; scoreColor: string; isUrgent: boolean }) {
  return (
    <div className="flex flex-col gap-5">
      {/* Metadata Grid */}
      <div className="grid grid-cols-2 md:grid-cols-3 gap-3">
        <MetadataCell label="Contract Value" value={formatCurrency(bid.value)} />
        <MetadataCell
          label="Deadline"
          value={bid.stage === "submitted" ? "Submitted" : `${bid.daysUntilDeadline}d remaining`}
          highlight={isUrgent}
          warning={isUrgent}
        />
        <MetadataCell label="Win Score" value={`${bid.score}%`} className={scoreColor} />
        <MetadataCell label="NAICS" value={bid.naics} />
        <MetadataCell label="Method" value={bid.method} />
        <MetadataCell
          label="Sections"
          value={`${bid.sectionsComplete}/${bid.sectionsTotal}`}
        />
      </div>

      {/* Progress */}
      <div className="flex items-center gap-3">
        <span className="text-xs text-ink60">Progress</span>
        <div className="flex-1 h-2 bg-ink15 rounded-full overflow-hidden">
          <div
            className="h-full bg-accent rounded-full transition-all"
            style={{ width: `${bid.sectionsTotal > 0 ? (bid.sectionsComplete / bid.sectionsTotal) * 100 : 0}%` }}
          />
        </div>
        <span className="text-xs text-ink70 font-mono">
          {bid.sectionsTotal > 0 ? Math.round((bid.sectionsComplete / bid.sectionsTotal) * 100) : 0}%
        </span>
      </div>

      {/* AI Analysis */}
      <div className="p-4 bg-ink10 border border-ink15 rounded-md">
        <div className="flex items-center gap-2 mb-2">
          <Icons.Sparkle size={14} className="text-accent" />
          <span className="text-xs font-semibold text-ink80">AI Analysis</span>
        </div>
        <p className="text-sm text-ink70 leading-relaxed">{bid.analysis}</p>
      </div>

      {/* Tags */}
      <div className="flex flex-wrap gap-2">
        <span className="px-2 py-1 bg-accent/15 text-accent text-xs font-medium rounded">
          {bid.department}
        </span>
        <span className="px-2 py-1 bg-ink15 text-ink70 text-xs font-medium rounded">
          {bid.classification}
        </span>
        {bid.tags.map((tag) => (
          <span
            key={tag}
            className="px-2 py-1 bg-ink15 text-ink70 text-xs font-medium rounded"
          >
            {tag}
          </span>
        ))}
      </div>
    </div>
  )
}

function ActivityTab({ bid }: { bid: Bid }) {
  return (
    <div className="flex flex-col">
      {bid.activity.map((activity, index) => (
        <div
          key={activity.id}
          className={`flex items-start gap-3 py-3 ${
            index !== bid.activity.length - 1 ? "border-b border-ink15" : ""
          }`}
        >
          <div
            className={`flex items-center justify-center w-7 h-7 rounded-full flex-shrink-0 ${
              activity.type === "agent"
                ? "bg-accent/15"
                : activity.type === "human"
                ? "bg-ok/15"
                : "bg-ink20"
            }`}
          >
            {activity.type === "agent" ? (
              <Icons.Bot size={12} className="text-accent" />
            ) : activity.type === "human" ? (
              <Icons.User size={12} className="text-ok" />
            ) : (
              <Icons.Check size={12} className="text-ink60" />
            )}
          </div>
          <div className="flex-1">
            <p className="text-sm text-ink80">
              {activity.agentName && (
                <span className="text-accent font-medium">{activity.agentName}</span>
              )}{" "}
              {activity.action}
            </p>
            <span className="text-xs text-ink50">{activity.timestamp}</span>
          </div>
        </div>
      ))}

      {bid.activity.length === 0 && (
        <div className="flex items-center justify-center py-8">
          <span className="text-sm text-ink50">No activity recorded</span>
        </div>
      )}
    </div>
  )
}

function DocumentsTab({ bid }: { bid: Bid }) {
  return (
    <div className="flex flex-col gap-2">
      {bid.documents.map((doc) => (
        <div
          key={doc.id}
          className="flex items-center justify-between p-3 bg-ink10 border border-ink15 rounded-md"
        >
          <div className="flex items-center gap-2">
            <Icons.File size={16} className="text-ink50" />
            <span className="text-sm text-ink80">{doc.name}</span>
          </div>
          <span
            className={`px-2 py-1 text-xs font-medium rounded ${
              doc.status === "complete"
                ? "bg-ok/15 text-ok"
                : "bg-ink20 text-ink60"
            }`}
          >
            {doc.status === "complete" ? "Complete" : "Pending"}
          </span>
        </div>
      ))}

      {bid.documents.length === 0 && (
        <div className="flex items-center justify-center py-8">
          <span className="text-sm text-ink50">No documents yet</span>
        </div>
      )}
    </div>
  )
}

function MetadataCell({
  label,
  value,
  className,
  highlight,
  warning,
}: {
  label: string
  value: string
  className?: string
  highlight?: boolean
  warning?: boolean
}) {
  return (
    <div className="flex flex-col gap-1 p-3 bg-ink10 border border-ink15 rounded-md">
      <span className="text-[10px] text-ink50 uppercase tracking-wide">{label}</span>
      <span
        className={`text-sm font-semibold ${
          warning ? "text-warn" : highlight ? "text-ok" : className || "text-ink90"
        }`}
      >
        {value}
      </span>
    </div>
  )
}