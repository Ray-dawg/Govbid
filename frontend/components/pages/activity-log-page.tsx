"use client"

import { Icons } from "@/components/icons"
import { useApp } from "@/app/page"

interface ActivityWithBid {
  id: string
  type: "agent" | "human" | "system"
  agentName?: string
  action: string
  timestamp: string
  bidTitle: string
  bidId: string
  department: string
}

export function ActivityLogPage() {
  const { bids } = useApp()

  // Flatten all activity from all bids and sort by timestamp (most recent first)
  const allActivity: ActivityWithBid[] = bids
    .flatMap((bid) =>
      bid.activity.map((act) => ({
        ...act,
        bidTitle: bid.title,
        bidId: bid.id,
        department: bid.department,
      }))
    )
    .sort((a, b) => {
      // Parse timestamps to ensure correct ordering regardless of format
      const dateA = new Date(a.timestamp).getTime()
      const dateB = new Date(b.timestamp).getTime()
      // Fall back to string comparison if parsing fails (NaN)
      if (isNaN(dateA) || isNaN(dateB)) return b.timestamp.localeCompare(a.timestamp)
      return dateB - dateA
    })

  return (
    <div className="flex flex-col gap-4 h-full">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold text-ink90">
          Activity Log ({allActivity.length} entries)
        </h2>
      </div>

      <div className="flex-1 overflow-auto">
        <div className="flex flex-col">
          {allActivity.map((activity, index) => (
            <div
              key={`${activity.bidId}-${activity.id}`}
              className={`flex items-start gap-4 px-4 py-3 ${
                index !== allActivity.length - 1 ? "border-b border-ink15" : ""
              }`}
            >
              {/* Icon */}
              <div
                className={`flex items-center justify-center w-8 h-8 rounded-full flex-shrink-0 ${
                  activity.type === "agent"
                    ? "bg-accent/15"
                    : activity.type === "human"
                    ? "bg-ok/15"
                    : "bg-ink20"
                }`}
              >
                {activity.type === "agent" ? (
                  <Icons.Bot size={14} className="text-accent" />
                ) : activity.type === "human" ? (
                  <Icons.User size={14} className="text-ok" />
                ) : (
                  <Icons.Check size={14} className="text-ink60" />
                )}
              </div>

              {/* Content */}
              <div className="flex-1 min-w-0">
                <p className="text-sm text-ink80">
                  {activity.agentName && (
                    <span className="text-accent font-medium">
                      {activity.agentName}
                    </span>
                  )}{" "}
                  {activity.action}
                </p>
                <div className="flex items-center gap-2 mt-1">
                  <span className="px-1.5 py-0.5 bg-accent/15 text-accent text-[10px] font-medium rounded">
                    {activity.department}
                  </span>
                  <span className="text-xs text-ink60 truncate">
                    {activity.bidTitle}
                  </span>
                </div>
              </div>

              {/* Timestamp */}
              <span className="text-xs text-ink50 flex-shrink-0">
                {activity.timestamp}
              </span>
            </div>
          ))}

          {allActivity.length === 0 && (
            <div className="flex items-center justify-center py-12">
              <span className="text-sm text-ink50">No activity recorded</span>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
