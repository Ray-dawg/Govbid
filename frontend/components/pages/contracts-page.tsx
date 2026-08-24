"use client"

import { useApp } from "@/app/page"
import { formatCurrency } from "@/lib/data"

export function ContractsPage() {
  const { bids } = useApp()

  // Get submitted and ready-to-submit bids
  const contractBids = bids.filter(
    (bid) => bid.stage === "submitted" || bid.stage === "ready"
  )

  return (
    <div className="flex flex-col gap-4 h-full">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold text-ink90">
          Contracts ({contractBids.length})
        </h2>
      </div>

      <div className="grid gap-3">
        {contractBids.map((bid) => (
          <div
            key={bid.id}
            className="flex items-center gap-4 p-4 bg-card border border-ink15 rounded-md hover:border-ink30 transition-colors"
          >
            <div className="flex-1">
              <h3 className="text-sm font-semibold text-ink90">{bid.title}</h3>
              <div className="flex items-center gap-2 mt-1 text-xs text-ink60">
                <span>{bid.buyer}</span>
                <span>·</span>
                <span className="font-mono">{bid.solicitation}</span>
              </div>
            </div>

            <div className="flex items-center gap-3">
              <span className="text-sm font-semibold text-ink80">
                {formatCurrency(bid.value)}
              </span>

              <span
                className={`px-2 py-1 text-xs font-medium rounded ${
                  bid.stage === "submitted"
                    ? "bg-ok/15 text-ok"
                    : "bg-accent/15 text-accent"
                }`}
              >
                {bid.stage === "submitted" ? "Submitted" : "Ready"}
              </span>

              <span className="px-2 py-1 bg-ink15 text-ink60 text-xs rounded">
                {bid.method}
              </span>

              <div className="flex gap-1.5">
                {bid.tags.map((tag) => (
                  <span
                    key={tag}
                    className="px-1.5 py-0.5 bg-ink15 text-ink70 text-[10px] font-medium rounded"
                  >
                    {tag}
                  </span>
                ))}
              </div>
            </div>
          </div>
        ))}

        {contractBids.length === 0 && (
          <div className="flex items-center justify-center py-12 bg-card border border-ink15 rounded-md">
            <span className="text-sm text-ink50">No contracts ready</span>
          </div>
        )}
      </div>
    </div>
  )
}
