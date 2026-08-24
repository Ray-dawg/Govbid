"use client"

import { useState, useCallback } from "react"
import { Icons } from "@/components/icons"
import { useApp } from "@/app/page"
import { BidCard } from "@/components/bid-card"
import { 
  stageInfo, 
  stageOrder, 
  departments, 
  formatCurrency, 
  getTotalValue, 
  getBidsByStage,
  getCriticalBids,
  getAvgWinScore,
  type Stage,
  type Bid
} from "@/lib/data"

const priorities = ["All", "CRITICAL", "HIGH", "MEDIUM", "LOW"]

export function PipelinePage() {
  const { bids, setBids } = useApp()
  const [searchQuery, setSearchQuery] = useState("")
  const [selectedDepartment, setSelectedDepartment] = useState("All")
  const [selectedPriority, setSelectedPriority] = useState("All")
  const [draggedBid, setDraggedBid] = useState<Bid | null>(null)
  const [dragOverStage, setDragOverStage] = useState<Stage | null>(null)

  const filteredBids = bids.filter((bid) => {
    const matchesSearch = 
      bid.title.toLowerCase().includes(searchQuery.toLowerCase()) ||
      bid.solicitation.toLowerCase().includes(searchQuery.toLowerCase())
    const matchesDept = selectedDepartment === "All" || bid.department === selectedDepartment
    const matchesPriority = selectedPriority === "All" || bid.priority === selectedPriority
    return matchesSearch && matchesDept && matchesPriority
  })

  const activeBids = filteredBids.filter(b => b.stage !== "submitted")
  const avgWinScore = getAvgWinScore(activeBids)
  const criticalCount = getCriticalBids(filteredBids).length
  const inReviewCount = getBidsByStage(filteredBids, "review").length
  const readyCount = getBidsByStage(filteredBids, "ready").length

  const handleDragStart = useCallback((bid: Bid) => {
    setDraggedBid(bid)
  }, [])

  const handleDragOver = useCallback((e: React.DragEvent, stage: Stage) => {
    e.preventDefault()
    setDragOverStage(stage)
  }, [])

  const handleDragLeave = useCallback(() => {
    setDragOverStage(null)
  }, [])

  const handleDrop = useCallback((stage: Stage) => {
    if (draggedBid && draggedBid.stage !== stage) {
      setBids(prev => prev.map(bid => 
        bid.id === draggedBid.id 
          ? { ...bid, stage, agent: stage === "submitted" ? null : bid.agent }
          : bid
      ))
    }
    setDraggedBid(null)
    setDragOverStage(null)
  }, [draggedBid, setBids])

  return (
    <div className="flex flex-col h-full gap-4">
      {/* Toolbar */}
      <div className="flex items-center gap-3">
        <div className="relative flex-1 max-w-xs">
          <Icons.Search size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-ink50" />
          <input
            type="text"
            placeholder="Search bids..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            className="w-full pl-9 pr-3 py-2 bg-ink10 border border-ink15 rounded-md text-sm text-ink90 placeholder:text-ink50 focus:outline-none focus:border-accent"
          />
        </div>
        
        <select
          value={selectedDepartment}
          onChange={(e) => setSelectedDepartment(e.target.value)}
          className="px-3 py-2 bg-ink10 border border-ink15 rounded-md text-sm text-ink80 focus:outline-none focus:border-accent appearance-none cursor-pointer"
        >
          <option value="All">All Departments</option>
          {departments.map(dept => (
            <option key={dept} value={dept}>{dept}</option>
          ))}
        </select>

        <select
          value={selectedPriority}
          onChange={(e) => setSelectedPriority(e.target.value)}
          className="px-3 py-2 bg-ink10 border border-ink15 rounded-md text-sm text-ink80 focus:outline-none focus:border-accent appearance-none cursor-pointer"
        >
          {priorities.map(p => (
            <option key={p} value={p}>{p === "All" ? "All Priorities" : p}</option>
          ))}
        </select>

        <button disabled className="flex items-center gap-2 px-3 py-2 bg-accent text-white rounded-md text-sm font-medium hover:bg-accent/90 transition-colors disabled:opacity-50 disabled:cursor-not-allowed" title="Coming soon">
          <Icons.Plus size={16} />
          New Bid
        </button>
      </div>

      {/* Metrics Strip */}
      <div className="flex gap-3">
        <MetricCard label="Pipeline Value" value={formatCurrency(getTotalValue(activeBids))} />
        <MetricCard label="Win Score Avg" value={`${avgWinScore}%`} highlight={avgWinScore >= 75} />
        <MetricCard label="In Review" value={String(inReviewCount)} />
        <MetricCard label="Urgent" value={String(criticalCount)} warning={criticalCount > 0} />
        <MetricCard label="Ready" value={String(readyCount)} />
      </div>

      {/* Kanban Board */}
      <div className="flex-1 overflow-x-auto pb-4">
        <div className="flex gap-3 h-full min-w-max">
          {stageOrder.map((stage) => {
            const stageBids = getBidsByStage(filteredBids, stage)
            const stageValue = getTotalValue(stageBids)
            const info = stageInfo[stage]
            const isDragOver = dragOverStage === stage

            return (
              <div
                key={stage}
                className={`
                  flex flex-col w-72 bg-ink05 rounded-lg border transition-colors
                  ${isDragOver ? "border-accent bg-ink10" : "border-ink15"}
                `}
                onDragOver={(e) => handleDragOver(e, stage)}
                onDragLeave={handleDragLeave}
                onDrop={() => handleDrop(stage)}
              >
                {/* Column Header */}
                <div className="flex items-center gap-2 p-3 border-b border-ink15">
                  <span className={`w-2 h-2 rounded-full ${getStageColor(stage)}`} />
                  <span className="text-sm font-medium text-ink90">{info.label}</span>
                  <span className="ml-auto text-xs text-ink50">
                    {stageBids.length} · {formatCurrency(stageValue)}
                  </span>
                </div>

                {/* Cards */}
                <div className="flex-1 overflow-y-auto p-2 flex flex-col gap-2">
                  {stageBids.map((bid) => (
                    <BidCard
                      key={bid.id}
                      bid={bid}
                      isDragging={draggedBid?.id === bid.id}
                      onDragStart={() => handleDragStart(bid)}
                    />
                  ))}
                  {stageBids.length === 0 && (
                    <div className="flex-1 flex items-center justify-center py-8 text-xs text-ink50">
                      {info.description}
                    </div>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      </div>
    </div>
  )
}

function MetricCard({ 
  label, 
  value, 
  highlight, 
  warning 
}: { 
  label: string
  value: string
  highlight?: boolean
  warning?: boolean
}) {
  return (
    <div className="flex flex-col gap-1 px-4 py-3 bg-ink10 border border-ink15 rounded-md">
      <span className="text-[11px] text-ink60 uppercase tracking-wide">{label}</span>
      <span className={`text-lg font-semibold ${warning ? "text-warn" : highlight ? "text-ok" : "text-ink90"}`}>
        {value}
      </span>
    </div>
  )
}

function getStageColor(stage: Stage): string {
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
