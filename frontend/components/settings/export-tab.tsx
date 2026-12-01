"use client"

import { toast } from "sonner"
import { ErrorNote, Panel } from "@/components/kit"
import { Button } from "@/components/ui/button"
import { api, saveBlob } from "@/lib/api"
import { useSession } from "@/lib/session"
import { useAction } from "@/lib/use-api"

export function ExportTab() {
  const { tenant } = useSession()
  const download = useAction(async () => {
    const { blob, filename } = await api.blob("/tenant/export")
    const stamp = new Date().toISOString().slice(0, 10)
    saveBlob(blob, filename ?? `govbid-export-${tenant?.slug ?? "business"}-${stamp}.json`)
    toast.success("Export downloaded.")
    return true
  })
  return (
    <Panel title="Export everything this business owns">
      <p className="text-[13px] text-ink70">
        Downloads one JSON file with this business&apos;s bids, drafts, company facts, settings and records. Passwords, mailbox secrets and other
        credentials are left out. The export itself is written to your audit log.
      </p>
      <div className="mt-3">
        <Button onClick={() => void download.run()} disabled={download.busy}>
          {download.busy ? "Preparing the file…" : "Download export"}
        </Button>
      </div>
      {download.error && <ErrorNote className="mt-3" error={download.error} />}
    </Panel>
  )
}
