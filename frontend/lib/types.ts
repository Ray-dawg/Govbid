// Shapes of what the GovBid API returns. They were taken from real responses of the running backend, not
// guessed: if the backend changes, the type check here is what tells you.

export type Stage =
  | "discovered"
  | "qualified"
  | "decomposition"
  | "drafting"
  | "review"
  | "ready"
  | "submitted"

export const STAGES: Stage[] = [
  "discovered",
  "qualified",
  "decomposition",
  "drafting",
  "review",
  "ready",
  "submitted",
]

export type Priority = "CRITICAL" | "HIGH" | "MEDIUM" | "LOW"
export type Label = "DIRECT" | "ARIBA" | "CONNECT_BRU" | "OTHER" | "UNKNOWN"
export type Verdict = "NO_BID" | "NEEDS_INPUT" | "PROCEED"
export type Severity = "info" | "attention" | "urgent"

export type Role = "owner" | "approver" | "viewer"

export interface User {
  id: string
  email: string
  role: Role
  /** may open the final send gate: an owner, or a person the owner named (viewers never) */
  can_release?: boolean
}

export type TenantStatus = "active" | "suspended" | "terminated" | "deleted" | (string & {})

/** The business the signed-in person belongs to. */
export interface TenantRef {
  id: string
  slug: string
  name: string
  status: TenantStatus
}

/** GET /api/auth/me */
/** Whether the signed-in person has a second factor (an authenticator app), and whether they must. */
export interface SecondFactorState {
  enrolled: boolean
  /** an owner, anyone with the release permission, and every member of the platform staff must have one */
  required: boolean
  recovery_codes_left: number
}

export interface Me extends User {
  tenant: TenantRef
  second_factor?: SecondFactorState
}

/** POST /api/auth/login. The session itself is an HttpOnly cookie; the browser gets no access token. */
export interface LoginResponse {
  token_type: "cookie"
  expires_at: string
  csrf_token: string
  user: User
  tenant: TenantRef
}

/**
 * A correct password does not sign a person in when they have, or must have, a second factor: the server answers with
 * a challenge instead, and no session cookie. "verify" = show a code from the authenticator (or a recovery code);
 * "enrol" = they must have one and have none, so set one up first.
 */
export interface MfaChallenge {
  kind: "verify" | "enrol"
  challenge: string
  expires_in: number
}

export type LoginOutcome = LoginResponse | { mfa: MfaChallenge }

/** What an authenticator app needs. Shown once, when a factor is being set up, and never again. */
export interface Enrolment {
  secret: string
  uri: string
  issuer: string
  account: string
}

/** A row of GET /api/bids (the bare tender plus its stage). */
export interface Bid {
  id: string
  title: string
  solicitation_number: string | null
  department: string | null
  description: string | null
  naics_code: string | null
  estimated_value: number | null
  closing_date: string | null
  published_date: string | null
  source: string | null
  source_url: string | null
  rfp_status: string
  created_at: string
  stage: Stage
  priority: Priority
  score: number | null
  go_no_go: boolean | null
  assigned_to: string | null
  stage_entered_at: string
  autodrive?: boolean
  scope_status?: "in_scope" | "out_of_scope" | "unknown"
  notice_type?: string | null
}

/** A row of GET /api/opportunities: the bid with what a person needs to triage it. */
export interface Opportunity {
  id: string
  title: string
  solicitation_number: string | null
  department: string | null
  estimated_value: number | null
  closing_date: string | null
  rfp_status: string
  source: string | null
  scope_status: "in_scope" | "out_of_scope" | "unknown"
  notice_type: string | null
  stage: Stage
  priority: Priority
  go_no_go: boolean | null
  score: number | null
  autodrive: boolean
  classification: Label | null
  autonomous_eligible: boolean | null
  documents_complete: boolean | null
  language: string | null
  decision: Verdict | null
  open_items: number
  pending_approval: string | null
}

export interface OpportunityList {
  opportunities: Opportunity[]
  total: number
  limit: number
  offset: number
}

export interface Requirement {
  id: string
  section_number: string | null
  criterion_id: string | null
  title: string | null
  description: string | null
  requirement_type: "mandatory" | "rated" | "informational"
  category: string
  weight: number | null
  origin: "rules" | "model" | "agent" | "manual"
  source_document_id: string | null
  source_label: string | null
  source_page: number | null
  source_quote: string | null
  compliance_status: string | null
}

export interface SectionIssue {
  code: string
  detail: string
  [k: string]: unknown
}

export interface Section {
  section_number: string
  title: string | null
  content: string
  status: "draft" | "review" | "final"
  agent_id: string | null
  version: number
  word_count: number | null
  fact_ids: string[]
  issues: SectionIssue[]
  blocking: boolean
  updated_at: string
}

export interface PriceLine {
  rate: string
  role: string
  unit: string
  extended: string
  quantity: string
  description: string
  rate_card_id: string
}

export interface Price {
  id: string
  seq: number
  rfp_id: string
  status: string
  lines: PriceLine[]
  total: number | null
  currency: string
  issues: SectionIssue[]
  created_by: string
  created_at: string
}

export interface Readiness {
  ready: boolean
  issues: { code: string; section?: string; detail: string }[]
}

export interface ClassificationRow {
  id: string
  label: Label
  method: string
  rules_version: string
  rationale: string
  evidence: { rule?: string; label?: string; emails?: string[]; negated?: boolean; quote?: string }[]
  conflicts: unknown[]
  blockers: unknown[]
  documents_complete: boolean
  language: string | null
  autonomous_eligible: boolean
  decided_by: string
  created_at: string
  content_hash: string | null
}

export interface ClassificationResponse {
  bid_id: string
  current: ClassificationRow | null
  history: ClassificationRow[]
}

export interface DecisionItem {
  code: string
  detail: string
  quote?: string
  source?: string
}

export interface DecisionRow {
  id: string
  verdict: Verdict
  stops: DecisionItem[]
  needs_input: DecisionItem[]
  facts: Record<string, unknown>[] | Record<string, unknown>
  controls: Record<string, unknown>
  rules_version: string
  decided_by: string
  created_at: string
  content_hash: string | null
}

export interface DecisionResponse {
  bid_id: string
  current: DecisionRow | null
  history: DecisionRow[]
}

export interface TenderDocument {
  id: string
  parent_id: string | null
  origin: string
  source_url: string | null
  name: string
  status: string
  reason: string | null
  detected_type: string | null
  size_bytes: number | null
  sha256: string | null
  page_count: number | null
  text_chars: number | null
  parse_method: string | null
  ocr_pages: number
  language: string | null
  resolved_by: string | null
  attempts: number
  fetched_at: string | null
  parsed_at: string | null
  stored: boolean
}

export interface Approval {
  id: string
  rfp_id: string
  checkpoint_type: "qualification" | "compliance" | "submission"
  status: "pending" | "approved" | "rejected"
  requested_by: string | null
  context: Record<string, any> | null
  reviewer_notes: string | null
  decided_by: string | null
  decided_at: string | null
  created_at: string
  stage_from: Stage
  stage_to: Stage
  applied_at: string | null
  apply_note: string | null
  artifact_hash: string
  decided_artifact_hash: string | null
}

export interface Escalation {
  id: string
  rfp_id: string
  kind: string
  reason: string
  detail: Record<string, unknown>
  raised_by: string
  created_at: string
  resolved_at: string | null
  resolved_by: string | null
  resolution: string | null
  title: string
  solicitation_number: string | null
}

export interface Controls {
  /** EFFECTIVE: true if the business's own switch, the platform's switch, or a suspension says so */
  kill_switch: boolean
  /** this business's own switch (the only one it can change) */
  tenant_kill_switch: boolean
  platform_kill_switch: boolean
  tenant_suspended: boolean
  dry_run: boolean
  unattended_value_cap: number
  autonomous_channels: string[]
  daily_token_budget: number
  per_bid_token_budget: number
  daily_spend_budget_usd: number
  per_bid_spend_budget_usd: number
  updated_at: string | null
  updated_by: string | null
}

export interface ControlsResponse {
  controls: Controls
  usage_today: { tokens: number; usd: number; unpriced: boolean }
}

export interface DeliveryInfo {
  channel: "email" | "whatsapp"
  status: string
  destination: string | null
  attempts: number
  error: string | null
  finished_at: string | null
}

export interface Notification {
  id: string
  dedupe_key: string
  kind: string
  severity: Severity
  rfp_id: string | null
  title: string
  body: string
  detail: Record<string, unknown>
  created_at: string
  read_at: string | null
  read_by: string | null
  bid_title: string | null
  solicitation_number: string | null
  deliveries: DeliveryInfo[]
}

export interface ChannelStatus {
  destination: string | null
  ready: boolean
  problem: string | null
  note?: string
}

export interface Channels {
  email: ChannelStatus
  whatsapp: ChannelStatus
  external_min_severity: Severity
  max_per_day_per_channel: number
  dry_run: boolean
  kill_switch: boolean
  would_leave_the_system: boolean
}

export interface Deadline {
  rfp_id: string
  title: string
  solicitation_number: string | null
  closing_at: string
  hours_left: number
  closed: boolean
  stage: Stage
  waiting_on: string[]
  severity: Severity
}

export interface Analytics {
  total_bids: number
  active_bids: number
  by_stage: Partial<Record<Stage, number>>
  by_department: Record<string, number>
  avg_tokens_per_run: number
  total_agent_runs: number
}

export interface KbFact {
  id: string
  kind: string
  key: string | null
  title: string
  statement: string
  data: Record<string, unknown>
  source: string | null
  verified: boolean
  verified_by: string | null
  verified_at: string | null
  expires_at: string | null
  active: boolean
  created_by: string
  created_at: string
  updated_at: string
  usable?: boolean
  [k: string]: unknown
}

export interface KbRate {
  id: string
  role: string
  unit: string
  rate: number | string
  source: string | null
  verified: boolean
  verified_by: string | null
  verified_at: string | null
  expires_at: string | null
  active: boolean
  created_by: string
  created_at: string
  usable?: boolean
  [k: string]: unknown
}

export interface PackageFile {
  name: string
  role: string
  bytes: number
  pages?: number
  sha256: string
  media_type?: string
}

export interface Plan {
  channel: "email" | "manual"
  destination: string | null
  mode: "dry_run" | "live"
  bid_value: number | null
  unattended: boolean
  reasons: string[]
}

export interface PackageResponse {
  package: {
    id: string
    status: string
    manifest: { files: PackageFile[] }
    issues?: { code: string; detail: string }[]
    sha256?: string
    created_at?: string
  } | null
  plan: Plan
  channel_problems: string[]
}

export interface Submission {
  id: string
  channel: "email" | "manual"
  mode: "dry_run" | "live"
  status: "sending" | "awaiting_confirmation" | "sent" | "rehearsed" | "failed" | "unknown"
  destination: string | null
  authorisation: string
  authorised_by: string
  receipt: Record<string, any> | null
  error: string | null
  created_at: string
  finished_at: string | null
  resolved_by: string | null
}

export interface OutcomeEvent {
  id: string
  kind: string
  source: "operator" | "feed" | "award_notice"
  recorded_by: string
  reference: string | null
  note: string | null
  detail: Record<string, any>
  occurred_at: string
  created_at: string
}

export interface Tracking {
  stage: Stage
  submitted: boolean
  state: string
  closed: boolean
  acknowledged_at: string | null
  award_notices: {
    id: string
    vendor_name: string | null
    award_value: number | null
    award_date: string | null
    source_url: string | null
    same_name_as_ours: boolean | null
  }[]
  timeline: OutcomeEvent[]
  submission: Submission | null
}

export interface AuditEntry {
  id?: string
  seq?: number
  event_type: string
  actor: string
  rfp_id: string | null
  subject: string | null
  detail: Record<string, unknown>
  created_at: string
  [k: string]: unknown
}

export interface JobInfo {
  id: string
  kind: string
  status: string
  outcome: string | null
  last_error: string | null
  attempts: number
  [k: string]: unknown
}
