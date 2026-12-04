"use client"

import { ChannelsTab } from "@/components/settings/channels-tab"
import { ControlsTab } from "@/components/settings/controls-tab"
import { ExportTab } from "@/components/settings/export-tab"
import { PreferencesTab } from "@/components/settings/preferences-tab"
import { SecurityTab } from "@/components/settings/security-tab"
import { SetupTab } from "@/components/settings/setup-tab"
import { SupportTab } from "@/components/settings/support-tab"
import { TeamTab } from "@/components/settings/team-tab"
import { Note, PageHeader } from "@/components/kit"
import { hrefFor, useRoute } from "@/lib/router"
import { OWNER_REASON, useRole } from "@/lib/session"
import { cn } from "@/lib/utils"

// Settings: this business's controls, setup checklist, team, mailboxes, preferences, support access and export.
// Everyone signed in can read the controls, the setup checklist and the team. The rest is the owner's; it is not
// shown to anyone else (the server refuses it anyway, this just keeps people from looking for it).

const TABS = [
  { id: "controls", label: "Controls", owner: false },
  { id: "setup", label: "Setup", owner: false },
  { id: "team", label: "Team", owner: false },
  { id: "security", label: "Security", owner: false },
  { id: "channels", label: "Mailboxes and alerts", owner: true },
  { id: "preferences", label: "Preferences", owner: true },
  { id: "support", label: "Support access", owner: true },
  { id: "export", label: "Export", owner: true },
] as const

type TabId = (typeof TABS)[number]["id"]

export function SettingsPage() {
  const route = useRoute()
  const { isOwner } = useRole()
  const asked = route.query.get("tab") ?? "controls"
  const known = TABS.find((t) => t.id === asked)
  const visible = TABS.filter((t) => isOwner || !t.owner)
  const active: TabId = known && (isOwner || !known.owner) ? known.id : "controls"
  const refused = known && known.owner && !isOwner

  return (
    <div className="mx-auto max-w-4xl space-y-5">
      <PageHeader
        title="Settings"
        subtitle="Whether anything may run or really be sent, how much may be spent, and how this business is set up."
      />
      <nav aria-label="Settings sections" className="border-b border-ink15">
        <ul className="-mb-px flex flex-wrap gap-1">
          {visible.map((t) => (
            <li key={t.id}>
              <a
                href={hrefFor("settings", [], t.id === "controls" ? {} : { tab: t.id })}
                aria-current={active === t.id ? "page" : undefined}
                className={cn(
                  "inline-flex items-center border-b-2 px-3 py-2 text-[13px] outline-none focus-visible:ring-2 focus-visible:ring-accent/50",
                  active === t.id ? "border-accent font-medium text-ink95" : "border-transparent text-ink60 hover:text-ink90",
                )}
              >
                {t.label}
              </a>
            </li>
          ))}
        </ul>
      </nav>
      {refused && <Note tone="warn">{OWNER_REASON} Showing the controls instead.</Note>}
      {active === "controls" && <ControlsTab />}
      {active === "setup" && <SetupTab />}
      {active === "team" && <TeamTab />}
      {active === "security" && <SecurityTab />}
      {active === "channels" && isOwner && <ChannelsTab />}
      {active === "preferences" && isOwner && <PreferencesTab />}
      {active === "support" && isOwner && <SupportTab />}
      {active === "export" && isOwner && <ExportTab />}
    </div>
  )
}
