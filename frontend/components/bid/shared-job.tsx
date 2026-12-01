"use client"

import { useEffect, useRef, useState } from "react"
import { ErrorNote, Note, Pill } from "@/components/kit"
import { api } from "@/lib/api"
import { words } from "@/lib/format"
import { useQuery } from "@/lib/use-api"
import type { JobInfo } from "@/lib/types"

const DONE = ["succeeded", "failed", "cancelled"]

const STATUS_TEXT: Record<string, string> = {
  queued: "Waiting for a worker to pick it up",
  running: "Running now",
  succeeded: "Finished",
  failed: "Failed",
  cancelled: "Cancelled",
}

/**
 * Follow one background job: ask the server every 2 seconds until it has finished, then show what it says
 * about the outcome, in its own words. ``onFinished`` is called once when the job reaches an end state.
 */
export function JobWatch({ jobId, label, onFinished }: { jobId: string; label: string; onFinished?: (job: JobInfo) => void }) {
  const [finished, setFinished] = useState(false)
  const q = useQuery(() => api.get<JobInfo>(`/jobs/${encodeURIComponent(jobId)}`), [jobId], {
    pollMs: finished ? undefined : 2000,
  })
  const told = useRef<string | null>(null)
  const cb = useRef(onFinished)
  useEffect(() => {
    cb.current = onFinished
  })

  useEffect(() => {
    setFinished(false)
    told.current = null
  }, [jobId])

  useEffect(() => {
    const job = q.data
    if (!job || !DONE.includes(job.status)) return
    setFinished(true)
    if (told.current !== job.id) {
      told.current = job.id
      cb.current?.(job)
    }
  }, [q.data])

  if (q.error && !q.data) return <ErrorNote error={q.error} onRetry={() => void q.reload()} />
  const job = q.data
  if (!job) {
    return (
      <p role="status" className="text-[13px] text-ink60">
        {label}: waiting for the server…
      </p>
    )
  }
  const done = DONE.includes(job.status)
  return (
    <div role="status" aria-live="polite" className="space-y-1.5 text-[13px]">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-ink90">{label}</span>
        <Pill tone={job.status === "succeeded" ? "ok" : job.status === "failed" ? "warn" : "muted"}>
          {STATUS_TEXT[job.status] ?? words(job.status)}
        </Pill>
        {!done && <span className="text-ink50">checking every 2 seconds</span>}
      </div>
      {job.outcome && (
        <p className="whitespace-pre-wrap text-ink80">
          <span className="text-ink60">Outcome: </span>
          {job.outcome}
        </p>
      )}
      {job.last_error && (
        <Note tone="warn">
          <span className="font-medium">The server reported: </span>
          {job.last_error}
        </Note>
      )}
      {done && !job.outcome && !job.last_error && <p className="text-ink60">The server gave no further detail.</p>}
      {q.error && <ErrorNote error={q.error} onRetry={() => void q.reload()} />}
    </div>
  )
}
