"use client"

import { Icons } from "./icons"
import { hrefFor, navigate, type PageId } from "@/lib/router"
import { useSession } from "@/lib/session"
import { useSystem } from "@/lib/system"

interface SidebarProps {
  expanded: boolean
  onToggle: () => void
  current: PageId
}

const navItems: { page: PageId; icon: keyof typeof Icons; label: string; badge?: "queue" | "inbox" }[] = [
  { page: "overview", icon: "House", label: "Overview" },
  { page: "queue", icon: "Alert", label: "Needs you", badge: "queue" },
  { page: "pipeline", icon: "Layers", label: "Pipeline" },
  { page: "opportunities", icon: "Search", label: "Opportunities" },
  { page: "knowledge", icon: "Briefcase", label: "Company facts" },
  { page: "notifications", icon: "Clock", label: "Inbox", badge: "inbox" },
  { page: "activity", icon: "Pulse", label: "Audit log" },
  { page: "settings", icon: "Gear", label: "Settings" },
]

export function Sidebar({ expanded, onToggle, current }: SidebarProps) {
  const { waiting, unread } = useSystem()
  const { tenant } = useSession()
  const counts = { queue: waiting, inbox: unread }
  const active: PageId = current === "bid" ? "pipeline" : current

  return (
    <aside
      aria-label="Main navigation"
      className="hidden md:flex flex-col bg-ink05 border-r border-ink15 transition-all duration-300 ease-[cubic-bezier(0.4,0,0.2,1)]"
      style={{ width: expanded ? 208 : 52 }}
    >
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
            <div className="truncate text-[10px] text-ink60" title={tenant?.name}>
              {tenant?.name ?? "CanadaBuys bid desk"}
            </div>
          </div>
        )}
      </div>

      <nav className="flex-1 py-2 px-2">
        <ul className="flex flex-col gap-1">
          {navItems.map((item) => {
            const Icon = Icons[item.icon]
            const isActive = active === item.page
            const n = item.badge ? counts[item.badge] : 0
            return (
              <li key={item.page}>
                <a
                  href={hrefFor(item.page)}
                  onClick={(e) => {
                    e.preventDefault()
                    navigate(hrefFor(item.page))
                  }}
                  aria-current={isActive ? "page" : undefined}
                  title={item.label}
                  className={`flex items-center gap-3 w-full px-2.5 py-2 rounded-md transition-colors ${
                    isActive ? "bg-accent/15 text-ink100" : "text-ink70 hover:bg-ink10 hover:text-ink90"
                  }`}
                >
                  <span className="relative">
                    <Icon size={18} />
                    {!expanded && n > 0 && <span className="absolute -right-1 -top-1 size-2 rounded-full bg-warn" aria-hidden />}
                  </span>
                  {expanded && (
                    <>
                      <span className="flex-1 text-[13px] font-medium">{item.label}</span>
                      {n > 0 && (
                        <span
                          className="rounded-full bg-warn/20 px-1.5 text-[11px] font-semibold text-warn"
                          aria-label={`${n} waiting`}
                        >
                          {n}
                        </span>
                      )}
                    </>
                  )}
                </a>
              </li>
            )
          })}
        </ul>
      </nav>
    </aside>
  )
}

/** The same destinations as the sidebar, as a scrolling row for narrow screens (the sidebar is hidden there). */
export function MobileNav({ current }: { current: PageId }) {
  const { waiting, unread } = useSystem()
  const counts = { queue: waiting, inbox: unread }
  const active: PageId = current === "bid" ? "pipeline" : current
  return (
    <nav aria-label="Main navigation" className="md:hidden overflow-x-auto border-b border-ink15 bg-ink05">
      <ul className="flex w-max gap-1 px-2 py-1.5">
        {navItems.map((item) => {
          const n = item.badge ? counts[item.badge] : 0
          const isActive = active === item.page
          return (
            <li key={item.page}>
              <a
                href={hrefFor(item.page)}
                onClick={(e) => {
                  e.preventDefault()
                  navigate(hrefFor(item.page))
                }}
                aria-current={isActive ? "page" : undefined}
                className={`flex items-center gap-1.5 whitespace-nowrap rounded-md px-3 py-1.5 text-[13px] font-medium ${
                  isActive ? "bg-accent/15 text-ink100" : "text-ink70 hover:bg-ink10"
                }`}
              >
                {item.label}
                {n > 0 && <span className="rounded-full bg-warn/20 px-1.5 text-[11px] font-semibold text-warn">{n}</span>}
              </a>
            </li>
          )
        })}
      </ul>
    </nav>
  )
}
