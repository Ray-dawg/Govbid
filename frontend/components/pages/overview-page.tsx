"use client"

import { Icons } from "@/components/icons"
import { useApp } from "@/app/page"
import { 
  stageInfo, 
  stageOrder, 
  formatCurrency, 
  getTotalValue, 
  getBidsByStage,
  getCriticalBids,
  getAvgWinScore
} from "@/lib/data"

export function OverviewPage() {
  const { bids } = useApp()
  
  const activeBids = bids.filter(b => b.stage !== "submitted")
  const submittedBids = getBidsByStage(bids, "submitted")
  const criticalBids = getCriticalBids(bids)
  const avgWinScore = getAvgWinScore(activeBids)

  return (
    <div className="flex flex-col gap-6">
      {/* Top Metrics */}
      <div className="grid grid-cols-4 gap-4">
        <MetricCard
          label="Total Pipeline"
          value={formatCurrency(getTotalValue(activeBids))}
          subtitle={`${activeBids.length} active bids`}
        />
        <MetricCard
          label="Avg Win Score"
          value={`${avgWinScore}%`}
          subtitle="Weighted probability"
          highlight={avgWinScore >= 75}
        />
        <MetricCard
          label="Critical Items"
          value={String(criticalBids.length)}
          subtitle="Due within 14 days"
          warning={criticalBids.length > 0}
        />
        <MetricCard
          label="Submitted"
          value={String(submittedBids.length)}
          subtitle="Awaiting evaluation"
        />
      </div>

      {/* Stage Distribution */}
      <section>
        <h2 className="text-sm font-semibold text-ink90 mb-3">Stage Distribution</h2>
        <div className="flex gap-3 overflow-x-auto pb-2">
          {stageOrder.map((stage) => {
            const stageBids = getBidsByStage(bids, stage)
            const stageValue = getTotalValue(stageBids)
            const info = stageInfo[stage]
            
            return (
              <div
                key={stage}
                className="flex flex-col gap-1 px-4 py-3 bg-card border border-ink15 rounded-md min-w-[140px]"
              >
                <div className="flex items-center gap-2">
                  <span className={`w-2 h-2 rounded-full ${getStageColor(stage)}`} />
                  <span className="text-xs text-ink60">{info.label}</span>
                </div>
                <span className="text-xl font-semibold text-ink90">{stageBids.length}</span>
                <span className="text-xs text-ink50">{formatCurrency(stageValue)}</span>
              </div>
            )
          })}
        </div>
      </section>

      {/* Critical Deadlines */}
      <section>
        <h2 className="text-sm font-semibold text-ink90 mb-3">Critical Deadlines</h2>
        {criticalBids.length === 0 ? (
          <div className="flex items-center justify-center py-8 bg-card border border-ink15 rounded-md">
            <span className="text-sm text-ink50">No critical deadlines</span>
          </div>
        ) : (
          <div className="flex flex-col gap-2">
            {[...criticalBids]
              .sort((a, b) => a.daysUntilDeadline - b.daysUntilDeadline)
              .map((bid) => (
                <div
                  key={bid.id}
                  className="flex items-center gap-4 px-4 py-3 bg-card border border-ink15 rounded-md hover:border-ink30 transition-colors"
                >
                  <div className="flex items-center justify-center w-8 h-8 bg-warn/10 rounded-md">
                    <Icons.Alert size={16} className="text-warn" />
                  </div>
                  <div className="flex-1">
                    <h3 className="text-sm font-medium text-ink90">{bid.title}</h3>
                    <div className="flex items-center gap-2 text-xs text-ink60">
                      <span>{bid.buyer}</span>
                      <span>·</span>
                      <span className="font-mono">{bid.solicitation}</span>
                    </div>
                  </div>
                  <div className="flex items-center gap-3">
                    <span className="px-2 py-1 bg-accent/15 text-accent text-xs font-medium rounded">
                      {bid.department}
                    </span>
                    <span className="text-sm font-semibold text-warn">
                      {bid.daysUntilDeadline}d
                    </span>
                  </div>
                </div>
              ))}
          </div>
        )}
      </section>

      {/* Recent Activity Summary */}
      <section>
        <h2 className="text-sm font-semibold text-ink90 mb-3">Recent Activity</h2>
        <div className="flex flex-col gap-2">
          {bids
            .flatMap((bid) => 
              bid.activity.slice(0, 1).map((act) => ({ ...act, bidTitle: bid.title, department: bid.department }))
            )
            .slice(0, 5)
            .map((activity) => (
              <div
                key={activity.id}
                className="flex items-center gap-3 px-4 py-2.5 bg-card border border-ink15 rounded-md"
              >
                <div className={`flex items-center justify-center w-6 h-6 rounded-full ${
                  activity.type === "agent" ? "bg-accent/15" : 
                  activity.type === "human" ? "bg-ok/15" : "bg-ink20"
                }`}>
                  {activity.type === "agent" ? (
                    <Icons.Bot size={12} className="text-accent" />
                  ) : activity.type === "human" ? (
                    <Icons.User size={12} className="text-ok" />
                  ) : (
                    <Icons.Check size={12} className="text-ink60" />
                  )}
                </div>
                <div className="flex-1">
                  <span className="text-xs text-ink80">
                    {activity.agentName && (
                      <span className="text-accent font-medium">{activity.agentName}</span>
                    )}{" "}
                    {activity.action}
                  </span>
                </div>
                <span className="px-1.5 py-0.5 bg-ink15 text-ink60 text-[10px] rounded">
                  {activity.department}
                </span>
                <span className="text-[10px] text-ink50">{activity.timestamp}</span>
              </div>
            ))}
        </div>
      </section>
    </div>
  )
}

function MetricCard({
  label,
  value,
  subtitle,
  highlight,
  warning,
}: {
  label: string
  value: string
  subtitle: string
  highlight?: boolean
  warning?: boolean
}) {
  return (
    <div className="flex flex-col gap-1 px-5 py-4 bg-card border border-ink15 rounded-md">
      <span className="text-xs text-ink60">{label}</span>
      <span className={`text-2xl font-bold ${warning ? "text-warn" : highlight ? "text-ok" : "text-ink95"}`}>
        {value}
      </span>
      <span className="text-xs text-ink50">{subtitle}</span>
    </div>
  )
}

function getStageColor(stage: string): string {
  switch (stage) {
    case "discovered": return "bg-ink60"
    case "qualified": return "bg-ink70"
    case "decomposition": return "bg-ink80"
    case "drafting": return "bg-accent"
    case "review": return "bg-accent"
    case "ready": return "bg-ok"
    case "submitted": return "bg-ok"
    default: return "bg-ink60"
  }
}
