import { PlatformApp } from "@/components/platform/app"

// The platform administration area: a second page, separate from the business bid desk at "/". It has its own
// sign-in and shares no session state with the tenant app.
export default function PlatformPage() {
  return <PlatformApp />
}
