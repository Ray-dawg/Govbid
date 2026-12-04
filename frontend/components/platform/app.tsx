"use client"

import { Component, useEffect, type ErrorInfo, type ReactNode } from "react"
import { ErrorNote, Loading } from "@/components/kit"
import { Button } from "@/components/ui/button"
import { AuditPanel } from "./audit-panel"
import { ControlsPanel } from "./controls-panel"
import { HealthPanel } from "./health-panel"
import { usePlatformAction } from "./hooks"
import { IngestionPanel } from "./ingestion-panel"
import { OverlapsPanel } from "./overlaps-panel"
import { PLATFORM_PAGES, platformHref, usePlatformRoute } from "./route"
import { PlatformSecurityPanel } from "./security-panel"
import { PlatformSessionProvider, usePlatformSession } from "./session"
import { PlatformSignIn } from "./sign-in"
import { SupportPanel } from "./support-panel"
import { TenantsPanel } from "./tenants-panel"
import { UsagePanel } from "./usage-panel"

/** The banner that is on every platform screen, signed in or not: this is not a business's bid desk. */
function Banner() {
  const { status, staff, signOut } = usePlatformSession()
  const out = usePlatformAction(signOut)
  return (
    <header className="border-b border-warn/40 bg-warn/10">
      <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-2">
        <div className="flex items-center gap-3">
          <span className="rounded border border-warn/50 px-2 py-0.5 text-[11px] font-bold uppercase tracking-wide text-ink95">Platform administration</span>
          <span className="text-xs text-ink70">Operating on every business. Handle with care.</span>
        </div>
        {status === "signed_in" && staff && (
          <div className="flex items-center gap-3 text-xs text-ink80">
            <span>
              Signed in as <span className="font-medium">{staff.email}</span>
            </span>
            <Button size="sm" variant="outline" disabled={out.busy} onClick={() => void out.run()}>
              {out.busy ? "Signing out…" : "Sign out"}
            </Button>
          </div>
        )}
      </div>
      {out.error && <ErrorNote className="m-2" error={out.error} />}
    </header>
  )
}

function Screens() {
  const route = usePlatformRoute()

  useEffect(() => {
    document.getElementById("platform-main")?.focus()
  }, [route.page])

  const page = (() => {
    switch (route.page) {
      case "tenants":
        return <TenantsPanel />
      case "usage":
        return <UsagePanel />
      case "health":
        return <HealthPanel />
      case "overlaps":
        return <OverlapsPanel />
      case "controls":
        return <ControlsPanel />
      case "audit":
        return <AuditPanel />
      case "ingestion":
        return <IngestionPanel />
      case "support":
        return <SupportPanel tenantId={route.arg} />
      case "security":
        return <PlatformSecurityPanel />
    }
  })()

  return (
    <div className="flex flex-1 flex-col md:flex-row">
      <nav aria-label="Platform administration" className="border-b border-ink15 bg-ink05 p-2 md:w-48 md:shrink-0 md:border-b-0 md:border-r md:p-3">
        <ul className="flex flex-wrap gap-1 md:flex-col">
          {PLATFORM_PAGES.map((p) => (
            <li key={p.id}>
              <a
                href={platformHref(p.id)}
                aria-current={route.page === p.id ? "page" : undefined}
                className={
                  route.page === p.id
                    ? "block rounded-md bg-accent/15 px-3 py-1.5 text-sm font-medium text-ink95"
                    : "block rounded-md px-3 py-1.5 text-sm text-ink70 hover:bg-ink10 hover:text-ink95"
                }
              >
                {p.label}
              </a>
            </li>
          ))}
        </ul>
      </nav>
      <main id="platform-main" tabIndex={-1} className="min-w-0 flex-1 overflow-auto p-4 outline-none md:p-6">
        {page}
      </main>
    </div>
  )
}

function Gate() {
  const { status, problem, recheck } = usePlatformSession()
  if (status === "checking") {
    return (
      <div className="flex flex-1 items-center justify-center">
        <Loading label="Checking your platform session" />
      </div>
    )
  }
  if (status === "unavailable") {
    return (
      <div className="mx-auto w-full max-w-md p-6">
        <ErrorNote error={problem ?? "Something went wrong."} onRetry={() => void recheck()} />
      </div>
    )
  }
  if (status === "signed_out") return <PlatformSignIn />
  return <Screens />
}

class Boundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null }
  static getDerivedStateFromError(error: Error) {
    return { error }
  }
  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("GovBid platform screen error:", error, info)
  }
  render() {
    if (this.state.error) {
      return (
        <div role="alert" className="mx-auto max-w-md p-8 text-center">
          <h1 className="mb-2 text-lg font-semibold text-ink90">This screen failed to draw</h1>
          <p className="mb-4 text-sm text-ink60">Nothing was changed by this. Reload the page; if it keeps happening, the platform audit log shows what the system did.</p>
          <Button onClick={() => this.setState({ error: null })}>Try again</Button>
        </div>
      )
    }
    return this.props.children
  }
}

export function PlatformApp() {
  return (
    <Boundary>
      <PlatformSessionProvider>
        <div className="flex min-h-screen flex-col bg-ink00 text-ink90">
          <a href="#platform-main" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-accent focus:px-3 focus:py-1 focus:text-white">
            Skip to content
          </a>
          <Banner />
          <Gate />
        </div>
      </PlatformSessionProvider>
    </Boundary>
  )
}
