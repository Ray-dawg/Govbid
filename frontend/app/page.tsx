"use client"

import { Component, useCallback, useEffect, useState, type ErrorInfo, type ReactNode } from "react"
import { MobileNav, Sidebar } from "@/components/sidebar"
import { TopBar } from "@/components/top-bar"
import { CopilotPanel } from "@/components/copilot-panel"
import { LoginScreen } from "@/components/login"
import { Loading } from "@/components/kit"
import { Toaster } from "@/components/ui/sonner"
import { OverviewPage } from "@/components/pages/overview-page"
import { PipelinePage } from "@/components/pages/pipeline-page"
import { OpportunitiesPage } from "@/components/pages/opportunities-page"
import { QueuePage } from "@/components/pages/queue-page"
import { BidPage } from "@/components/pages/bid-page"
import { KnowledgePage } from "@/components/pages/knowledge-page"
import { NotificationsPage } from "@/components/pages/notifications-page"
import { ActivityPage } from "@/components/pages/activity-page"
import { SettingsPage } from "@/components/pages/settings-page"
import { SessionProvider, useSession } from "@/lib/session"
import { SystemProvider } from "@/lib/system"
import { useRoute } from "@/lib/router"

type Theme = "dark" | "light"
const THEME_KEY = "govbid.theme"

class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null }
  static getDerivedStateFromError(error: Error) {
    return { error }
  }
  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("GovBid screen error:", error, info)
  }
  render() {
    if (this.state.error) {
      return (
        <div role="alert" className="flex h-screen w-screen items-center justify-center bg-ink00">
          <div className="max-w-md text-center">
            <h1 className="mb-2 text-lg font-semibold text-ink90">This screen failed to draw</h1>
            <p className="mb-4 text-sm text-ink60">
              Nothing was changed by this. Reload the page; if it keeps happening, the audit log shows what the
              system did.
            </p>
            <button
              onClick={() => this.setState({ error: null })}
              className="rounded-md bg-accent px-4 py-2 text-sm font-medium text-white hover:bg-accent/90"
            >
              Try again
            </button>
          </div>
        </div>
      )
    }
    return this.props.children
  }
}

function Shell() {
  const route = useRoute()
  const [expanded, setExpanded] = useState(true)
  const [copilotOpen, setCopilotOpen] = useState(false)
  const [theme, setTheme] = useState<Theme>("dark")

  const applyTheme = useCallback((t: Theme) => {
    setTheme(t)
    document.documentElement.classList.toggle("dark", t === "dark")
    try {
      window.localStorage.setItem(THEME_KEY, t)
    } catch {
      /* the choice just does not persist */
    }
  }, [])

  useEffect(() => {
    const saved = window.localStorage.getItem(THEME_KEY)
    if (saved === "light" || saved === "dark") applyTheme(saved)
    else setTheme(document.documentElement.classList.contains("dark") ? "dark" : "light")
  }, [applyTheme])

  // Move focus to the page heading region on navigation so keyboard and screen-reader users land at the top.
  useEffect(() => {
    document.getElementById("main")?.focus()
  }, [route.page, route.segments[0]])

  const page = (() => {
    switch (route.page) {
      case "overview":
        return <OverviewPage />
      case "pipeline":
        return <PipelinePage />
      case "opportunities":
        return <OpportunitiesPage />
      case "queue":
        return <QueuePage />
      case "bid":
        return <BidPage bidId={route.segments[0]} tab={route.segments[1]} />
      case "knowledge":
        return <KnowledgePage />
      case "notifications":
        return <NotificationsPage />
      case "activity":
        return <ActivityPage />
      case "settings":
        return <SettingsPage />
    }
  })()

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-ink00">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-accent focus:px-3 focus:py-1 focus:text-white">
        Skip to content
      </a>
      <Sidebar expanded={expanded} onToggle={() => setExpanded(!expanded)} current={route.page} />
      <div className="flex flex-1 flex-col overflow-hidden">
        <TopBar
          page={route.page}
          copilotOpen={copilotOpen}
          onCopilotToggle={() => setCopilotOpen(!copilotOpen)}
          theme={theme}
          onTheme={() => applyTheme(theme === "dark" ? "light" : "dark")}
        />
        <MobileNav current={route.page} />
        <main id="main" tabIndex={-1} className="flex-1 overflow-auto p-6 outline-none">
          {page}
        </main>
      </div>
      <CopilotPanel open={copilotOpen} onClose={() => setCopilotOpen(false)} />
      <Toaster position="bottom-right" />
    </div>
  )
}

function Gate() {
  const { status } = useSession()
  if (status === "checking") {
    return (
      <div className="flex h-screen items-center justify-center bg-ink00">
        <Loading label="Checking your session" />
      </div>
    )
  }
  if (status === "signed_out") return <LoginScreen />
  return (
    <SystemProvider>
      <Shell />
    </SystemProvider>
  )
}

export default function GovBidApp() {
  return (
    <ErrorBoundary>
      <SessionProvider>
        <Gate />
      </SessionProvider>
    </ErrorBoundary>
  )
}
