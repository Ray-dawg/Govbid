"use client"

import { useState, useEffect, createContext, useContext, useCallback, Component, type ReactNode, type ErrorInfo } from "react"
import { Icons } from "@/components/icons"
import { Sidebar } from "@/components/sidebar"
import { TopBar } from "@/components/top-bar"
import { CopilotPanel } from "@/components/copilot-panel"
import { BidDetailModal } from "@/components/bid-detail-modal"
import { OverviewPage } from "@/components/pages/overview-page"
import { PipelinePage } from "@/components/pages/pipeline-page"
import { AnalyticsPage } from "@/components/pages/analytics-page"
import { DocumentsPage } from "@/components/pages/documents-page"
import { ContractsPage } from "@/components/pages/contracts-page"
import { ActivityLogPage } from "@/components/pages/activity-log-page"
import { SettingsPage } from "@/components/pages/settings-page"
import { bidsData, type Bid, type Page } from "@/lib/data"

type Theme = "dark" | "light"

export interface AIStrategy {
  focusTags: string[]
  focusDepartments: string[]
  minValue: number
  maxValue: number
  keywords: string[]
  enabled: boolean
}

export interface NotificationSettings {
  deadlineAlerts: boolean
  agentCompletion: boolean
  emailDigest: boolean
}

export interface AIConfig {
  humanInTheLoop: boolean
  autoQualification: boolean
  autoSubmit: boolean
}

export const defaultAIStrategy: AIStrategy = {
  focusTags: [],
  focusDepartments: [],
  minValue: 0,
  maxValue: 0,
  keywords: [],
  enabled: false,
}

interface AppContextType {
  theme: Theme
  setTheme: (theme: Theme) => void
  bids: Bid[]
  setBids: React.Dispatch<React.SetStateAction<Bid[]>>
  selectedBid: Bid | null
  setSelectedBid: (bid: Bid | null) => void
  aiStrategy: AIStrategy
  setAIStrategy: React.Dispatch<React.SetStateAction<AIStrategy>>
  copilotBid: Bid | null
  setCopilotBid: (bid: Bid | null) => void
  notifications: NotificationSettings
  setNotifications: React.Dispatch<React.SetStateAction<NotificationSettings>>
  aiConfig: AIConfig
  setAiConfig: React.Dispatch<React.SetStateAction<AIConfig>>
}

export const AppContext = createContext<AppContextType | null>(null)

export function useApp() {
  const context = useContext(AppContext)
  if (!context) throw new Error("useApp must be used within AppContext")
  return context
}

class AppErrorBoundary extends Component<{ children: ReactNode }, { hasError: boolean }> {
  constructor(props: { children: ReactNode }) {
    super(props)
    this.state = { hasError: false }
  }

  static getDerivedStateFromError() {
    return { hasError: true }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("GovBid AI error:", error, info)
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="flex h-screen w-screen items-center justify-center bg-ink00">
          <div className="text-center">
            <h1 className="text-lg font-semibold text-ink90 mb-2">Something went wrong</h1>
            <p className="text-sm text-ink60 mb-4">An unexpected error occurred.</p>
            <button
              onClick={() => this.setState({ hasError: false })}
              className="px-4 py-2 bg-accent text-white text-sm font-medium rounded-md hover:bg-accent/90"
            >
              Try Again
            </button>
          </div>
        </div>
      )
    }
    return this.props.children
  }
}

export default function GovBidAI() {
  const [currentPage, setCurrentPage] = useState<Page>("pipeline")
  const [sidebarExpanded, setSidebarExpanded] = useState(true)
  const [copilotOpen, setCopilotOpen] = useState(false)
  const [theme, setTheme] = useState<Theme>("dark")
  const [bids, setBids] = useState<Bid[]>(bidsData)
  const [selectedBid, setSelectedBid] = useState<Bid | null>(null)
  const [aiStrategy, setAIStrategy] = useState<AIStrategy>(defaultAIStrategy)
  const [copilotBid, setCopilotBid] = useState<Bid | null>(null)
  const [notifications, setNotifications] = useState<NotificationSettings>({
    deadlineAlerts: true,
    agentCompletion: true,
    emailDigest: false,
  })
  const [aiConfig, setAiConfig] = useState<AIConfig>({
    humanInTheLoop: true,
    autoQualification: false,
    autoSubmit: false,
  })

  // Sync initial theme state with DOM on mount
  useEffect(() => {
    const isDark = document.documentElement.classList.contains("dark")
    setTheme(isDark ? "dark" : "light")
  }, [])

  const handleThemeChange = useCallback((newTheme: Theme) => {
    setTheme(newTheme)
    if (newTheme === "dark") {
      document.documentElement.classList.add("dark")
    } else {
      document.documentElement.classList.remove("dark")
    }
  }, [])

  const renderPage = () => {
    switch (currentPage) {
      case "overview":
        return <OverviewPage />
      case "pipeline":
        return <PipelinePage />
      case "analytics":
        return <AnalyticsPage />
      case "documents":
        return <DocumentsPage />
      case "contracts":
        return <ContractsPage />
      case "activity":
        return <ActivityLogPage />
      case "settings":
        return <SettingsPage />
      default:
        return <PipelinePage />
    }
  }

  return (
    <AppErrorBoundary>
      <AppContext.Provider value={{ theme, setTheme: handleThemeChange, bids, setBids, selectedBid, setSelectedBid, aiStrategy, setAIStrategy, copilotBid, setCopilotBid, notifications, setNotifications, aiConfig, setAiConfig }}>
        <div className="flex h-screen w-screen overflow-hidden bg-ink00">
          <Sidebar
            expanded={sidebarExpanded}
            onToggle={() => setSidebarExpanded(!sidebarExpanded)}
            currentPage={currentPage}
            onPageChange={setCurrentPage}
          />

          <div className="flex flex-1 flex-col overflow-hidden">
            <TopBar
              currentPage={currentPage}
              copilotOpen={copilotOpen}
              onCopilotToggle={() => setCopilotOpen(!copilotOpen)}
            />

            <main className="flex-1 overflow-auto p-6">
              {renderPage()}
            </main>
          </div>

          <CopilotPanel
            open={copilotOpen}
            onClose={() => setCopilotOpen(false)}
          />

          {selectedBid && (
            <BidDetailModal
              bid={selectedBid}
              onClose={() => setSelectedBid(null)}
            />
          )}
        </div>
      </AppContext.Provider>
    </AppErrorBoundary>
  )
}
