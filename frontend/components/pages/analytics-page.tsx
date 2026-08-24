"use client"

import { useApp } from "@/app/page"
import { Icons } from "@/components/icons"
import { formatCurrency, departments, type Bid } from "@/lib/data"

const agents = [
  "Ingestion Agent",
  "Qualification Agent", 
  "Decomposer Agent",
  "Pricing Agent",
  "Architecture Agent",
  "Writer Agent",
  "Compliance Agent",
]

export function AnalyticsPage() {
  const { bids } = useApp()
  const activeBids = bids.filter(b => b.stage !== "submitted")

  // Bids sorted by score
  const sortedByScore = [...activeBids].sort((a, b) => b.score - a.score)

  // Pipeline by department
  const deptStats = departments.map(dept => {
    const deptBids = activeBids.filter(b => b.department === dept)
    return {
      dept,
      count: deptBids.length,
      value: deptBids.reduce((sum, b) => sum + b.value, 0),
    }
  }).sort((a, b) => b.value - a.value)

  const maxDeptValue = Math.max(...deptStats.map(d => d.value), 1)

  // Priority breakdown
  const priorityCounts = {
    CRITICAL: activeBids.filter(b => b.priority === "CRITICAL").length,
    HIGH: activeBids.filter(b => b.priority === "HIGH").length,
    MEDIUM: activeBids.filter(b => b.priority === "MEDIUM").length,
    LOW: activeBids.filter(b => b.priority === "LOW").length,
  }

  // Agent activity
  const agentCounts = agents.map(agent => ({
    agent,
    count: activeBids.filter(b => b.agent === agent).length,
    active: activeBids.some(b => b.agent === agent),
  }))

  return (
    <div className="grid grid-cols-2 gap-4 h-full">
      {/* Win Score Distribution */}
      <div className="flex flex-col bg-card border border-ink15 rounded-md overflow-hidden">
        <div className="px-4 py-3 border-b border-ink15">
          <h2 className="text-sm font-semibold text-ink90">Win Score Distribution</h2>
        </div>
        <div className="flex-1 overflow-y-auto p-4">
          <div className="flex flex-col gap-2.5">
            {sortedByScore.map((bid) => (
              <div key={bid.id} className="flex items-center gap-3">
                <div className="flex-1 min-w-0">
                  <span className="text-xs text-ink80 truncate block">{bid.title}</span>
                </div>
                <div className="w-32 h-2 bg-ink15 rounded-full overflow-hidden">
                  <div
                    className={`h-full rounded-full ${getScoreBarColor(bid.score)}`}
                    style={{ width: `${bid.score}%` }}
                  />
                </div>
                <span className={`text-xs font-semibold w-8 text-right ${getScoreTextColor(bid.score)}`}>
                  {bid.score}%
                </span>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* Pipeline by Department */}
      <div className="flex flex-col bg-card border border-ink15 rounded-md overflow-hidden">
        <div className="px-4 py-3 border-b border-ink15">
          <h2 className="text-sm font-semibold text-ink90">Pipeline by Department</h2>
        </div>
        <div className="flex-1 overflow-y-auto p-4">
          <div className="flex flex-col gap-3">
            {deptStats.map((stat) => (
              <div key={stat.dept} className="flex items-center gap-3">
                <span className="w-12 text-xs font-medium text-ink80">{stat.dept}</span>
                <div className="flex-1 h-5 bg-ink15 rounded overflow-hidden">
                  <div
                    className="h-full bg-accent/80 rounded"
                    style={{ width: `${(stat.value / maxDeptValue) * 100}%` }}
                  />
                </div>
                <div className="flex items-center gap-2 text-xs">
                  <span className="text-ink60">{stat.count} bids</span>
                  <span className="text-ink80 font-medium w-14 text-right">
                    {formatCurrency(stat.value)}
                  </span>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* Priority Breakdown */}
      <div className="flex flex-col bg-card border border-ink15 rounded-md overflow-hidden">
        <div className="px-4 py-3 border-b border-ink15">
          <h2 className="text-sm font-semibold text-ink90">Priority Breakdown</h2>
        </div>
        <div className="flex-1 p-4">
          <div className="grid grid-cols-2 gap-3 h-full">
            <PriorityCard label="CRITICAL" count={priorityCounts.CRITICAL} color="warn" />
            <PriorityCard label="HIGH" count={priorityCounts.HIGH} color="ink80" />
            <PriorityCard label="MEDIUM" count={priorityCounts.MEDIUM} color="ink60" />
            <PriorityCard label="LOW" count={priorityCounts.LOW} color="ink50" />
          </div>
        </div>
      </div>

      {/* Active Agents */}
      <div className="flex flex-col bg-card border border-ink15 rounded-md overflow-hidden">
        <div className="px-4 py-3 border-b border-ink15">
          <h2 className="text-sm font-semibold text-ink90">Active Agents</h2>
        </div>
        <div className="flex-1 overflow-y-auto p-4">
          <div className="flex flex-col gap-2">
            {agentCounts.map(({ agent, count, active }) => (
              <div
                key={agent}
                className={`flex items-center gap-3 px-3 py-2 rounded-md ${
                  active ? "bg-accent/10" : "bg-ink10"
                }`}
              >
                <div className={`flex items-center justify-center w-6 h-6 rounded-full ${
                  active ? "bg-accent/20" : "bg-ink20"
                }`}>
                  <Icons.Bot size={12} className={active ? "text-accent" : "text-ink50"} />
                </div>
                <span className={`flex-1 text-sm ${active ? "text-accent font-medium" : "text-ink60"}`}>
                  {agent}
                </span>
                <span className={`text-xs font-semibold ${active ? "text-accent" : "text-ink50"}`}>
                  {count}
                </span>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}

const priorityColorMap: Record<string, string> = {
  warn: "text-warn",
  ink80: "text-ink80",
  ink60: "text-ink60",
  ink50: "text-ink50",
}

function PriorityCard({ label, count, color }: { label: string; count: number; color: string }) {
  const textClass = priorityColorMap[color] || "text-ink60"
  return (
    <div className="flex flex-col items-center justify-center gap-1 p-4 bg-ink10 rounded-md">
      <span className={`text-3xl font-bold ${textClass}`}>{count}</span>
      <span className={`text-xs font-semibold ${textClass}`}>{label}</span>
    </div>
  )
}

function getScoreBarColor(score: number): string {
  if (score >= 80) return "bg-ok"
  if (score >= 60) return "bg-accent"
  return "bg-warn"
}

function getScoreTextColor(score: number): string {
  if (score >= 80) return "text-ok"
  if (score >= 60) return "text-accent"
  return "text-warn"
}
