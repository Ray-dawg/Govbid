import type { Metadata, Viewport } from 'next'
import { Outfit, IBM_Plex_Mono } from 'next/font/google'
import './globals.css'

const outfit = Outfit({ 
  subsets: ["latin"],
  weight: ["400", "500", "600", "700", "800"],
  variable: "--font-outfit"
})

const ibmPlexMono = IBM_Plex_Mono({ 
  subsets: ["latin"],
  weight: ["400", "500", "600", "700"],
  variable: "--font-ibm-plex-mono"
})

// Every page is rendered per request: the nonce in the Content-Security-Policy is different each time, and the
// scripts Next emits must carry it. (A prerendered page could not.)
export const dynamic = 'force-dynamic'

export const metadata: Metadata = {
  title: 'GovBid AI — bid desk',
  description: 'Prepares Government of Canada bids for a person to approve. Nothing is sent without approval.',
}

export const viewport: Viewport = {
  themeColor: '#08090c',
}

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode
}>) {
  return (
    <html lang="en" className="dark" suppressHydrationWarning>
      <body className={`${outfit.variable} ${ibmPlexMono.variable} font-sans antialiased`}>
        {children}
      </body>
    </html>
  )
}
