"use client"

import { OnboardingList } from "@/components/onboarding-card"
import { ErrorNote, Loading, Panel } from "@/components/kit"
import { api } from "@/lib/api"
import type { Onboarding } from "@/lib/tenant-types"
import { useQuery } from "@/lib/use-api"

/** The setup checklist, always reachable (the Overview shows it only while a required step is missing). */
export function SetupTab() {
  const q = useQuery(() => api.get<Onboarding>("/tenant/onboarding"), [], { pollMs: 30_000 })
  return (
    <Panel title="Setup checklist">
      {q.loading && <Loading label="Loading the checklist" />}
      {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} />}
      {q.data && <OnboardingList data={q.data} />}
    </Panel>
  )
}
