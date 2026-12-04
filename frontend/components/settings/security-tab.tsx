"use client"

import { SecurityPanel, type SecurityApi } from "@/components/security-panel"
import { api } from "@/lib/api"
import { useRole } from "@/lib/session"
import type { Enrolment, Me } from "@/lib/types"

// The signed-in person's own second factor. The same screen for every role that can change anything; a viewer can read it.

const businessSecurityApi: SecurityApi = {
  status: async () => (await api.get<Me>("/auth/me")).second_factor,
  begin: (code) => api.post<Enrolment>("/auth/mfa/enrol/begin", code ? { code } : {}),
  confirm: (code) => api.post<{ recovery_codes: string[] }>("/auth/mfa/enrol/confirm", { code }),
  newCodes: (code) => api.post<{ recovery_codes: string[] }>("/auth/mfa/recovery-codes", { code }),
}

export function SecurityTab() {
  const { canWork } = useRole()
  return <SecurityPanel api={businessSecurityApi} canChange={canWork} who="you" />
}
