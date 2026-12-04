"use client"

import { SecurityPanel, type SecurityApi } from "@/components/security-panel"
import { platformApi } from "@/lib/platform-api"

// A member of the platform staff's own second factor (every member must have one).

const platformSecurityApi: SecurityApi = {
  status: async () => (await platformApi.me()).second_factor,
  begin: (code) => platformApi.mfaBegin(code),
  confirm: (code) => platformApi.mfaConfirm(code),
  newCodes: (code) => platformApi.mfaRecoveryCodes(code),
}

export function PlatformSecurityPanel() {
  return (
    <div className="mx-auto max-w-3xl space-y-4">
      <h1 className="text-lg font-semibold text-ink95">Security</h1>
      <SecurityPanel api={platformSecurityApi} who="staff" />
    </div>
  )
}
