// Shapes of the business-level (tenant) endpoints. Written from the API contract: passwords and mailbox secrets
// are never part of any response, so no type here has a place to hold one.

import type { Controls, Role } from "./types"

export interface TenantInfo {
  tenant: { id: string; slug: string; name: string; status: string; created_at: string }
  you: { email: string; role: Role }
}

export interface OnboardingItem {
  key: string
  label: string
  done: boolean
  required: boolean
  detail: string
  /** a hash route such as "#/company" or "#/settings" */
  where: string | null
}

export interface Onboarding {
  items: OnboardingItem[]
  ready_to_bid: boolean
}

export interface TeamUser {
  id: string
  email: string
  role: Role
  can_release: boolean
  is_active: boolean
  last_login_at: string | null
  created_at: string
  /** has set up a second factor */
  mfa_enrolled?: boolean
  /** must have one: an owner, or anyone with the release permission */
  mfa_required?: boolean
}

export type ChannelKind = "bid_email" | "notify" | "whatsapp"

export interface ChannelState {
  configured: boolean
  enabled: boolean
  /** non-secret settings only */
  config: Record<string, unknown>
  /** whether a password is stored; the password itself is never returned */
  secret_set: boolean
  /** WhatsApp only: false while the platform has WhatsApp switched off (alerts go by email only) */
  platform_available?: boolean
  updated_at: string | null
  updated_by: string | null
}

export type ChannelsResponse = { channels: Record<ChannelKind, ChannelState> }

export interface TenantSettings {
  interest: { departments: string[]; categories: string[]; keywords: string[] }
  /** null = the platform's own value applies */
  min_hours_to_close: number | null
  notify_min_severity: string | null
  notify_max_per_day: number | null
  effective: { min_hours_to_close: number }
}

export interface SupportGrant {
  id: string
  reason: string
  granted_by: string
  created_at: string
  expires_at: string
  revoked_at: string | null
  active: boolean
}

/** Why the system is halted, in words, or null when nothing is halting it. */
export function haltReason(c: Pick<Controls, "kill_switch" | "tenant_kill_switch" | "platform_kill_switch" | "tenant_suspended">): string | null {
  if (c.tenant_suspended) return "This business is suspended. Nothing runs and nothing is sent. Contact the platform operator."
  if (c.platform_kill_switch) return "Halted by the platform operator. Nothing runs and nothing is sent for any business until they switch it off."
  if (c.tenant_kill_switch) return "Halted by your own kill switch. Nothing runs and nothing is sent."
  if (c.kill_switch) return "The kill switch is on. Nothing runs and nothing is sent."
  return null
}
