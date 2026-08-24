"use client"

import { Icons } from "./icons"
import { type Page } from "@/lib/data"

interface SidebarProps {
  expanded: boolean
  onToggle: () => void
  currentPage: Page
  onPageChange: (page: Page) => void
}

const navItems: { page: Page; icon: keyof typeof Icons; label: string }[] = [
  { page: "overview", icon: "House", label: "Overview" },
  { page: "pipeline", icon: "Layers", label: "Pipeline" },
  { page: "analytics", icon: "BarChart", label: "Analytics" },
  { page: "documents", icon: "File", label: "Documents" },
  { page: "contracts", icon: "Briefcase", label: "Contracts" },
  { page: "activity", icon: "Pulse", label: "Activity Log" },
]

export function Sidebar({ expanded, onToggle, currentPage, onPageChange }: SidebarProps) {
  return (
    <aside
      aria-label="Main navigation"
      className="hidden md:flex flex-col bg-ink05 border-r border-ink15 transition-all duration-300 ease-[cubic-bezier(0.4,0,0.2,1)]"
      style={{ width: expanded ? 200 : 52 }}
    >
      {/* Logo */}
      <div className="flex items-center gap-3 p-3 border-b border-ink15">
        <button
          onClick={onToggle}
          aria-label={expanded ? "Collapse sidebar" : "Expand sidebar"}
          className="flex items-center justify-center w-7 h-7 rounded-full bg-accent hover:bg-accent/90 transition-colors"
        >
          <span className="text-sm font-bold text-white">G</span>
        </button>
        {expanded && (
          <div className="overflow-hidden">
            <div className="text-sm font-semibold text-ink95">GovBid AI</div>
            <div className="text-[10px] text-ink60">CanadaBuys OS</div>
          </div>
        )}
      </div>

      {/* Nav Items */}
      <nav className="flex-1 py-2 px-2">
        <ul className="flex flex-col gap-1">
          {navItems.map((item) => {
            const Icon = Icons[item.icon]
            const isActive = currentPage === item.page
            return (
              <li key={item.page}>
                <button
                  onClick={() => onPageChange(item.page)}
                  aria-current={isActive ? "page" : undefined}
                  className={`
                    flex items-center gap-3 w-full px-2.5 py-2 rounded-md transition-colors
                    ${isActive 
                      ? "bg-accent/15 text-ink100" 
                      : "text-ink70 hover:bg-ink10 hover:text-ink80"
                    }
                  `}
                >
                  <span className={isActive ? "text-accent" : ""}>
                    <Icon size={18} />
                  </span>
                  {expanded && (
                    <span className="text-[13px] font-medium">{item.label}</span>
                  )}
                </button>
              </li>
            )
          })}
        </ul>
      </nav>

      {/* Settings at bottom */}
      <div className="border-t border-ink15 p-2">
        <button
          onClick={() => onPageChange("settings")}
          aria-current={currentPage === "settings" ? "page" : undefined}
          className={`
            flex items-center gap-3 w-full px-2.5 py-2 rounded-md transition-colors
            ${currentPage === "settings" 
              ? "bg-accent/15 text-ink100" 
              : "text-ink70 hover:bg-ink10 hover:text-ink80"
            }
          `}
        >
          <span className={currentPage === "settings" ? "text-accent" : ""}>
            <Icons.Gear size={18} />
          </span>
          {expanded && (
            <span className="text-[13px] font-medium">Settings</span>
          )}
        </button>
      </div>
    </aside>
  )
}
