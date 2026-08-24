"use client"

import { Icons } from "./icons"
import { useApp } from "@/app/page"
import { formatCurrency, getPriorityColor, type Bid } from "@/lib/data"

interface BidCardProps {
  bid: Bid
  isDragging?: boolean
  onDragStart?: () => void
}

export function BidCard({ bid, isDragging, onDragStart }: BidCardProps) {
  const { setSelectedBid } = useApp()
  
  const scoreColor = bid.score >= 80 ? "text-ok" : bid.score >= 60 ? "text-accent" : "text-warn"
  const scoreStrokeColor = bid.score >= 80 ? "#2dd4a0" : bid.score >= 60 ? "#3b9eff" : "#ef6461"
  const circumference = 2 * Math.PI * 12
  const strokeDashoffset = circumference - (bid.score / 100) * circumference
  const isUrgent = bid.daysUntilDeadline > 0 && bid.daysUntilDeadline <= 14

  return (
    <div
      draggable
      tabIndex={0}
      role="button"
      aria-label={`${bid.title} — ${bid.priority} priority, score ${bid.score}%`}
      onDragStart={(e) => {
        e.dataTransfer.effectAllowed = "move"
        onDragStart?.()
      }}
      onClick={() => setSelectedBid(bid)}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault()
          setSelectedBid(bid)
        }
      }}
      className={`
        group flex flex-col gap-2.5 p-3 bg-card border border-ink15 rounded-md cursor-pointer
        transition-all duration-150 focus:outline-none focus:ring-2 focus:ring-accent/50
        hover:translate-y-[-1px] hover:shadow-lg hover:shadow-ink00/50 hover:border-ink30
        ${isDragging ? "opacity-50" : ""}
      `}
    >
      {/* Solicitation */}
      <div className="flex items-start justify-between gap-2">
        <span className="font-mono text-[11px] text-ink50">{bid.solicitation}</span>
        {/* Score Ring */}
        <div className="relative flex items-center justify-center w-[30px] h-[30px]" role="img" aria-label={`Win score: ${bid.score}%`}>
          <svg className="w-full h-full -rotate-90" aria-hidden="true">
            <circle
              cx="15"
              cy="15"
              r="12"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.5"
              className="text-ink20"
            />
            <circle
              cx="15"
              cy="15"
              r="12"
              fill="none"
              stroke={scoreStrokeColor}
              strokeWidth="2.5"
              strokeDasharray={circumference}
              strokeDashoffset={strokeDashoffset}
              strokeLinecap="round"
            />
          </svg>
          <span className={`absolute text-[9px] font-semibold ${scoreColor}`}>
            {bid.score}
          </span>
        </div>
      </div>

      {/* Title */}
      <h3 className="text-[13px] font-semibold text-ink90 leading-tight line-clamp-2">
        {bid.title}
      </h3>

      {/* Tags */}
      <div className="flex flex-wrap gap-1.5">
        <span className="px-1.5 py-0.5 bg-accent/15 text-accent text-[10px] font-medium rounded">
          {bid.department}
        </span>
        {bid.tags.map((tag) => (
          <span
            key={tag}
            className="px-1.5 py-0.5 bg-ink15 text-ink70 text-[10px] font-medium rounded"
          >
            {tag}
          </span>
        ))}
      </div>

      {/* Progress */}
      <div className="flex items-center gap-2">
        <div className="flex-1 h-1 bg-ink15 rounded-full overflow-hidden">
          <div
            className="h-full bg-accent rounded-full transition-all"
            style={{ width: `${bid.sectionsTotal > 0 ? (bid.sectionsComplete / bid.sectionsTotal) * 100 : 0}%` }}
          />
        </div>
        <span className="text-[10px] text-ink60 font-mono">
          {bid.sectionsComplete}/{bid.sectionsTotal}
        </span>
      </div>

      {/* Bottom row */}
      <div className="flex items-center justify-between pt-1 border-t border-ink15">
        <div className="flex items-center gap-2">
          {/* Priority */}
          <span className={`text-[10px] font-semibold ${getPriorityColor(bid.priority)}`}>
            {bid.priority}
          </span>
          {/* Value */}
          <span className="text-[11px] text-ink70 font-medium">
            {formatCurrency(bid.value)}
          </span>
        </div>

        <div className="flex items-center gap-2">
          {/* Days until deadline */}
          {bid.stage !== "submitted" && bid.daysUntilDeadline > 0 && (
            <span className={`flex items-center gap-1 text-[10px] ${isUrgent ? "text-warn" : "text-ink60"}`}>
              {isUrgent && <Icons.Alert size={12} />}
              {bid.daysUntilDeadline}d
            </span>
          )}
          
          {/* Assignee */}
          {bid.assigneeInitials ? (
            <div className="flex items-center justify-center w-5 h-5 bg-ink20 rounded-full">
              <span className="text-[9px] font-medium text-ink80">{bid.assigneeInitials}</span>
            </div>
          ) : (
            <div className="flex items-center justify-center w-5 h-5 bg-ink15 rounded-full border border-dashed border-ink30" aria-label="Unassigned">
              <span className="text-[9px] text-ink50" aria-hidden="true">?</span>
            </div>
          )}
        </div>
      </div>

      {/* Active Agent */}
      {bid.agent && (
        <div className="flex items-center gap-1.5 px-2 py-1 bg-accent/10 rounded text-accent">
          <Icons.Bot size={12} />
          <span className="text-[10px] font-medium">{bid.agent}</span>
        </div>
      )}
    </div>
  )
}

