"use client"

import { ApprovalCard } from "@/components/approval-card"
import { AttemptsPanel } from "@/components/bid/shared-sub-attempts"
import type { PackageData } from "@/components/bid/shared-sub-bits"
import { FilesPanel } from "@/components/bid/shared-sub-files"
import { PackagePanel } from "@/components/bid/shared-sub-package"
import { ErrorNote, Note } from "@/components/kit"
import { api } from "@/lib/api"
import { useSystem } from "@/lib/system"
import { useQuery } from "@/lib/use-api"
import type { Stage } from "@/lib/types"
import type { AttemptRow } from "@/components/bid/shared-sub-bits"

export function SubmissionTab({ bidId }: { bidId: string }) {
  const sys = useSystem()
  const pkg = useQuery(() => api.get<PackageData>(`/bids/${bidId}/package`), [bidId])
  const sub = useQuery(() => api.get<{ stage: Stage | null; submissions: AttemptRow[] }>(`/bids/${bidId}/submission`), [bidId])

  const pending = sys.approvals.filter((a) => a.rfp_id === bidId && a.checkpoint_type === "submission" && a.status === "pending")

  // whatever changed here can change the plan, the package, the approval and what has happened
  const refresh = async () => {
    await Promise.all([pkg.reload(), sub.reload(), sys.reload()])
  }

  return (
    <div className="space-y-4">
      {!sys.known && (
        <ErrorNote
          error={sys.error ?? "Loading what is waiting on you…"}
          onRetry={() => void sys.reload()}
        />
      )}
      {sys.known && sys.error && (
        <Note tone="warn">The list of decisions waiting on you could not be refreshed ({sys.error.message}); what is shown may be out of date.</Note>
      )}
      {pending.map((a) => (
        <ApprovalCard key={a.id} approval={a} onDone={() => void refresh()} />
      ))}
      <PackagePanel bidId={bidId} pkg={pkg} onChanged={() => void sys.reload()} />
      <FilesPanel bidId={bidId} onChanged={() => void refresh()} />
      <AttemptsPanel bidId={bidId} sub={sub} onChanged={() => void refresh()} />
    </div>
  )
}
