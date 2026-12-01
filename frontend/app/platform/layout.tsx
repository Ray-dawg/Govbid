import type { Metadata } from "next"

export const metadata: Metadata = {
  title: "GovBid platform administration",
  description: "Platform staff only.",
  robots: { index: false, follow: false },
}

export default function PlatformLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return children
}
