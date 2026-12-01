"use client"

import type { Plan, Submission } from "@/lib/types"

// Shapes and wording for the submission tab. The package's manifest is richer than lib/types.ts lists, so the
// parts this tab reads are described here (taken from a real response of the backend).

export interface ManifestFile {
  name: string
  role: string
  bytes: number
  pages?: number | null
  sha256: string
  media_type?: string
  send?: boolean
  origin?: string
}

export interface PackageRow {
  id: string
  status: string
  sha256?: string
  issues?: { code: string; detail: string }[]
  total_bytes?: number
  created_by?: string
  created_at?: string
  manifest: {
    files: ManifestFile[]
    email?: { subject: string; body: string }
    forms?: { requirement_id: string; title: string | null; satisfied: boolean }[]
    limits?: { page_limit: number | null; max_file_bytes: number; max_message_bytes: number }
  }
}

export interface PackageData {
  package: PackageRow | null
  plan: Plan
  channel_problems: string[]
}

export interface BuildResult {
  ready: boolean
  blockers: string[]
  package: PackageRow
  plan: Plan
}

export interface Attachment {
  id: string
  requirement_id: string | null
  kind: "form" | "supporting" | "not_applicable"
  name: string
  filename: string | null
  media_type: string | null
  sha256: string | null
  bytes: number | null
  note: string | null
  uploaded_by: string
  active: boolean
  created_at: string
}

export interface RequiredForm {
  id: string
  title: string | null
  description: string | null
}

export interface AttemptRow extends Submission {
  package_id?: string
  approval_id?: string
}

export interface HandoffData {
  generated_at: string
  tender: {
    title: string
    solicitation_number: string | null
    department: string | null
    closing_at: string | null
    hours_to_close: number | null
    notice_url: string | null
    contact: { name: string | null; email: string | null; phone: string | null }
  }
  classification: { label: string; rationale: string; blockers: string[] } | null
  how_to_submit: string[]
  documents: { id: string; name: string; status: string; download: string | null }[]
}

export const KIND_TEXT: Record<Attachment["kind"], string> = {
  form: "Completed form",
  supporting: "Supporting file",
  not_applicable: "Marked not applicable",
}

/** What each attempt status means, in plain words. Colour is never the only signal. */
export const ATTEMPT_TEXT: Record<Submission["status"], { label: string; tone: "ok" | "warn" | "accent" | "muted"; meaning: string }> = {
  sending: { label: "Sending", tone: "accent", meaning: "A send is in progress right now." },
  rehearsed: { label: "Rehearsed", tone: "muted", meaning: "A rehearsal: nothing was sent." },
  sent: {
    label: "Sent",
    tone: "ok",
    meaning: "Accepted by the sending mail server. That is not proof that the buyer has it.",
  },
  awaiting_confirmation: {
    label: "Waiting for a person",
    tone: "accent",
    meaning: "A person must submit it by hand, then confirm it here.",
  },
  failed: { label: "Failed", tone: "warn", meaning: "Definitely not sent." },
  unknown: {
    label: "Outcome unknown",
    tone: "warn",
    meaning: "It may or may not have been delivered. It will never be retried automatically: a person decides.",
  },
}
