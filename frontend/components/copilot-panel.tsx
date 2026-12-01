"use client"

export function CopilotPanel({ open, onClose }: { open: boolean; onClose: () => void }) {
  void onClose
  return open ? <aside className="w-80 border-l border-ink15 p-4 text-sm text-ink60">Copilot: not built yet</aside> : null
}
