"use client"

import { useState } from "react"
import { EmptyState, ErrorNote, Note, PageHeader } from "@/components/kit"
import { Button } from "@/components/ui/button"
import { platformApi, type IngestionFeed } from "@/lib/platform-api"
import { usePlatformAction, usePlatformQuery } from "./hooks"
import { Await, DataTable } from "./ui"

const FEEDS: { feed: IngestionFeed; label: string; help: string }[] = [
  { feed: "open", label: "Load all open tenders", help: "The full file of tenders that are open now." },
  { feed: "new", label: "Load new tenders", help: "The file of tenders published recently." },
]

/** Reads the public CanadaBuys open-data files. The result is shared data: every business sees the same tenders. */
export function IngestionPanel() {
  const runs = usePlatformQuery(() => platformApi.ingestionRuns(), [])
  const [started, setStarted] = useState<string | null>(null)
  const start = usePlatformAction((feed: IngestionFeed) => platformApi.startIngestion(feed))

  return (
    <div className="space-y-4">
      <PageHeader
        title="Ingestion"
        subtitle="Reads the public CanadaBuys open-data files. The tenders found are shared by every business."
        actions={
          <Button variant="outline" size="sm" onClick={() => void runs.reload()}>
            Refresh list
          </Button>
        }
      />
      <div className="flex flex-wrap gap-2">
        {FEEDS.map((f) => (
          <Button
            key={f.feed}
            variant="outline"
            disabled={start.busy}
            title={f.help}
            onClick={async () => {
              setStarted(null)
              const answer = await start.run(f.feed)
              if (answer) {
                setStarted(`Started the “${answer.feed}” feed. It runs in the background; refresh the list to follow it.`)
                void runs.reload()
              }
            }}
          >
            {f.label}
          </Button>
        ))}
      </div>
      {start.error && <ErrorNote error={start.error} />}
      {started && (
        <Note tone="ok">
          <span role="status">{started}</span>
        </Note>
      )}
      <Await query={runs} label="Loading ingestion runs">
        {({ runs: rows }) =>
          rows.length === 0 ? <EmptyState title="No ingestion runs yet" /> : <DataTable rows={rows} caption="Ingestion runs" />
        }
      </Await>
    </div>
  )
}
