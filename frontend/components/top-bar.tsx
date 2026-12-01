"use client"

import { Icons } from "./icons"
import { Pill } from "@/components/kit"
import { Button } from "@/components/ui/button"
import { hrefFor, navigate, type PageId } from "@/lib/router"
import { useSession } from "@/lib/session"
import { useSystem } from "@/lib/system"
import { haltReason } from "@/lib/tenant-types"

const TITLES: Record<PageId, string> = {
  overview: "Overview",
  queue: "Needs you",
  pipeline: "Pipeline",
  opportunities: "Opportunities",
  bid: "Bid",
  knowledge: "Company facts",
  notifications: "Inbox",
  activity: "Audit log",
  settings: "Settings",
}

interface TopBarProps {
  page: PageId
  copilotOpen: boolean
  onCopilotToggle: () => void
  theme: "dark" | "light"
  onTheme: () => void
}

export function TopBar({ page, copilotOpen, onCopilotToggle, theme, onTheme }: TopBarProps) {
  const { controls, error } = useSystem()
  const { user, tenant, signOut } = useSession()
  const c = controls?.controls
  const halt = c ? haltReason(c) : null

  return (
    <header className="flex h-14 items-center justify-between gap-4 border-b border-ink15 bg-ink00 px-6">
      <div className="flex min-w-0 items-baseline gap-3">
        <h1 className="text-lg font-semibold text-ink95">{TITLES[page]}</h1>
        {tenant && (
          <span className="hidden truncate text-xs text-ink60 sm:inline" title={`Signed in to ${tenant.name}`}>
            {tenant.name}
          </span>
        )}
      </div>

      <div className="flex items-center gap-3">
        {/* The state that decides whether anything can leave the system is always visible. */}
        <button
          onClick={() => navigate(hrefFor("settings"))}
          className="flex items-center gap-2 rounded-md px-1 py-0.5 hover:bg-ink10"
          aria-label="Open the system controls"
        >
          {error && !c ? (
            <Pill tone="warn">Status unknown</Pill>
          ) : c?.tenant_suspended ? (
            <Pill tone="warn" title={halt ?? undefined}>SUSPENDED</Pill>
          ) : c?.platform_kill_switch ? (
            <Pill tone="warn" title={halt ?? undefined}>HALTED by platform</Pill>
          ) : c?.kill_switch ? (
            <Pill tone="warn" title={halt ?? "The kill switch is on: nothing runs and nothing is sent"}>HALTED</Pill>
          ) : c?.dry_run ? (
            <Pill tone="accent" title="Dry-run is on: nothing leaves the system; messages are rehearsed and kept">Dry-run</Pill>
          ) : c ? (
            <Pill tone="warn" title="Dry-run is off: approved bids and alerts can really be sent">LIVE</Pill>
          ) : null}
        </button>

        <Button size="sm" variant="ghost" onClick={onTheme} aria-label={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}>
          {theme === "dark" ? <Icons.Sun size={16} /> : <Icons.Moon size={16} />}
        </Button>

        <button
          onClick={onCopilotToggle}
          aria-expanded={copilotOpen}
          aria-label={copilotOpen ? "Close copilot" : "Open copilot"}
          className={`flex items-center gap-2 rounded-md px-3 py-1.5 text-sm font-medium transition-colors ${
            copilotOpen ? "bg-accent text-white" : "bg-ink10 text-ink80 hover:bg-ink15 hover:text-ink90"
          }`}
        >
          <Icons.Sparkle size={16} />
          Copilot
        </button>

        <div className="flex items-center gap-2 border-l border-ink15 pl-3">
          <span className="hidden text-xs text-ink60 sm:inline" title={user?.email}>
            {user?.email}
            {user && <span className="ml-1.5 rounded bg-ink10 px-1.5 py-0.5 text-[10px] font-medium text-ink70">{user.role}</span>}
          </span>
          <Button size="sm" variant="outline" onClick={() => void signOut()}>
            Sign out
          </Button>
        </div>
      </div>
    </header>
  )
}
