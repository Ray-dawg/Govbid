"use client"

import { Icons } from "./icons"
import { useApp } from "@/app/page"
import { getTotalValue, formatCurrency, type Page } from "@/lib/data"

const pageInfo: Record<Page, { title: string; showBidCount?: boolean }> = {
  overview: { title: "Overview" },
  pipeline: { title: "Bid Pipeline", showBidCount: true },
  analytics: { title: "Analytics" },
  documents: { title: "Documents" },
  contracts: { title: "Contracts" },
  activity: { title: "Activity Log" },
  settings: { title: "Settings" },
}

interface TopBarProps {
  currentPage: Page
  copilotOpen: boolean
  onCopilotToggle: () => void
}

export function TopBar({ currentPage, copilotOpen, onCopilotToggle }: TopBarProps) {
  const { bids } = useApp()
  const info = pageInfo[currentPage]
  const activeBids = bids.filter(b => b.stage !== "submitted")
  const totalValue = getTotalValue(activeBids)

  return (
    <header className="flex items-center justify-between h-14 px-6 border-b border-ink15 bg-ink00">
      <div className="flex items-center gap-3">
        <h1 className="text-lg font-semibold text-ink95">{info.title}</h1>
        {info.showBidCount && (
          <span className="text-sm text-ink60">
            {activeBids.length} opportunities · {formatCurrency(totalValue)}
          </span>
        )}
      </div>
      
      <button
        onClick={onCopilotToggle}
        aria-expanded={copilotOpen}
        aria-label={copilotOpen ? "Close AI Copilot" : "Open AI Copilot"}
        className={`
          flex items-center gap-2 px-3 py-1.5 rounded-md text-sm font-medium transition-colors
          ${copilotOpen 
            ? "bg-accent text-white" 
            : "bg-ink10 text-ink80 hover:bg-ink15 hover:text-ink90"
          }
        `}
      >
        <Icons.Sparkle size={16} />
        Copilot
      </button>
    </header>
  )
}
