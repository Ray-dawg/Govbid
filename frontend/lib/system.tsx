"use client"

import { createContext, useContext, useMemo, type ReactNode } from "react"
import { api, type ApiError } from "./api"
import { useQuery } from "./use-api"
import type { Approval, ControlsResponse, Escalation, Notification } from "./types"

// What every screen needs to know about the system as a whole: is it halted, is it a rehearsal, how much is
// waiting on the person. Polled; refreshed at once after any action that could change it.

interface Snapshot {
  controls: ControlsResponse | null
  approvals: Approval[]
  escalations: Escalation[]
  unread: number
}

interface System extends Snapshot {
  /** false until the first load has succeeded: until then "0 waiting" means nothing, it only means unknown */
  known: boolean
  loading: boolean
  error: ApiError | null
  reload: () => Promise<void>
  /** approvals + open queue items: what is waiting on you */
  waiting: number
}

const Ctx = createContext<System | null>(null)

export function useSystem(): System {
  const v = useContext(Ctx)
  if (!v) throw new Error("useSystem must be used inside <SystemProvider>")
  return v
}

async function load(): Promise<Snapshot> {
  const [controls, approvals, escalations, notes] = await Promise.all([
    api.get<ControlsResponse>("/controls"),
    api.get<{ approvals: Approval[] }>("/approvals"),
    api.get<{ escalations: Escalation[] }>("/escalations"),
    api.get<{ notifications: Notification[]; unread: number }>("/notifications", { unread: true, limit: 1 }),
  ])
  return {
    controls,
    approvals: approvals.approvals,
    escalations: escalations.escalations,
    unread: notes.unread,
  }
}

export function SystemProvider({ children }: { children: ReactNode }) {
  const q = useQuery(load, [], { pollMs: 15_000 })
  const value = useMemo<System>(() => {
    const d = q.data
    return {
      controls: d?.controls ?? null,
      approvals: d?.approvals ?? [],
      escalations: d?.escalations ?? [],
      unread: d?.unread ?? 0,
      known: d !== null,
      loading: q.loading,
      error: q.error,
      reload: q.reload,
      waiting: (d?.approvals.length ?? 0) + (d?.escalations.length ?? 0),
    }
  }, [q.data, q.loading, q.error, q.reload])
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}
