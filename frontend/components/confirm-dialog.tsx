"use client"

import type { ReactNode } from "react"
import { ErrorNote } from "@/components/kit"
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogAction,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import type { ApiError } from "@/lib/api"
import { cn } from "@/lib/utils"

/**
 * A confirmation that says exactly what will happen. It stays open while the server is working and when the
 * server refuses (the refusal is shown here, verbatim), and closes only when the caller closes it after success.
 */
export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  children,
  confirmLabel,
  busyLabel = "Working…",
  busy,
  error,
  onConfirm,
  confirmDisabled,
  danger,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  description: ReactNode
  children?: ReactNode
  confirmLabel: string
  busyLabel?: string
  busy: boolean
  error: ApiError | null
  onConfirm: () => void
  confirmDisabled?: boolean
  danger?: boolean
}) {
  return (
    <AlertDialog open={open} onOpenChange={(o) => (busy ? undefined : onOpenChange(o))}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription asChild>
            <div className="space-y-2 text-[13px] leading-relaxed text-ink80">{description}</div>
          </AlertDialogDescription>
        </AlertDialogHeader>
        {children}
        {error && <ErrorNote error={error} />}
        <AlertDialogFooter>
          <AlertDialogCancel disabled={busy}>Cancel</AlertDialogCancel>
          <AlertDialogAction
            disabled={busy || confirmDisabled}
            className={cn(danger && "bg-warn text-white hover:bg-warn/90")}
            onClick={(e) => {
              e.preventDefault() // keep the dialog open until the server has answered
              onConfirm()
            }}
          >
            {busy ? busyLabel : confirmLabel}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
