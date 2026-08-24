"use client"

import { Icons } from "@/components/icons"
import { useApp } from "@/app/page"

export function DocumentsPage() {
  const { bids } = useApp()

  // Flatten all documents from all bids
  const allDocuments = bids.flatMap((bid) =>
    bid.documents.map((doc) => ({
      ...doc,
      bidTitle: bid.title,
      bidId: bid.id,
      department: bid.department,
    }))
  )

  return (
    <div className="flex flex-col gap-4 h-full">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold text-ink90">
          All Documents ({allDocuments.length})
        </h2>
      </div>

      <div className="flex-1 overflow-auto bg-card border border-ink15 rounded-md">
        <table className="w-full">
          <thead>
            <tr className="border-b border-ink15 bg-ink05">
              <th className="px-4 py-3 text-left text-xs font-semibold text-ink60 uppercase tracking-wide">
                Document
              </th>
              <th className="px-4 py-3 text-left text-xs font-semibold text-ink60 uppercase tracking-wide">
                Bid
              </th>
              <th className="px-4 py-3 text-left text-xs font-semibold text-ink60 uppercase tracking-wide">
                Department
              </th>
              <th className="px-4 py-3 text-left text-xs font-semibold text-ink60 uppercase tracking-wide">
                Status
              </th>
            </tr>
          </thead>
          <tbody>
            {allDocuments.map((doc, index) => (
              <tr
                key={`${doc.bidId}-${doc.id}`}
                className={`border-b border-ink15 hover:bg-ink10 transition-colors ${
                  index % 2 === 1 ? "bg-ink05/50" : ""
                }`}
              >
                <td className="px-4 py-3">
                  <div className="flex items-center gap-2">
                    <Icons.File size={16} className="text-ink50" />
                    <span className="text-sm text-ink80">{doc.name}</span>
                  </div>
                </td>
                <td className="px-4 py-3">
                  <span className="text-sm text-ink70">{doc.bidTitle}</span>
                </td>
                <td className="px-4 py-3">
                  <span className="px-2 py-1 bg-accent/15 text-accent text-xs font-medium rounded">
                    {doc.department}
                  </span>
                </td>
                <td className="px-4 py-3">
                  <span
                    className={`px-2 py-1 text-xs font-medium rounded ${
                      doc.status === "complete"
                        ? "bg-ok/15 text-ok"
                        : "bg-ink20 text-ink60"
                    }`}
                  >
                    {doc.status === "complete" ? "Complete" : "Pending"}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>

        {allDocuments.length === 0 && (
          <div className="flex items-center justify-center py-12">
            <span className="text-sm text-ink50">No documents found</span>
          </div>
        )}
      </div>
    </div>
  )
}
