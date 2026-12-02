import { NextResponse, type NextRequest } from "next/server"

import { buildCsp, newNonce } from "@/lib/csp"

/**
 * Runs before every page request: mints a one-time nonce, and sets the Content-Security-Policy on both the
 * request (so Next puts the nonce on the scripts it emits) and the response (so the browser enforces it).
 * API calls are forwarded by the rewrite in next.config.mjs and never pass through here.
 */
export function proxy(request: NextRequest) {
  const nonce = newNonce()
  const csp = buildCsp(nonce, process.env.NODE_ENV === "development")

  const headers = new Headers(request.headers)
  headers.set("x-nonce", nonce)
  headers.set("Content-Security-Policy", csp)

  const response = NextResponse.next({ request: { headers } })
  response.headers.set("Content-Security-Policy", csp)
  return response
}

export const config = {
  matcher: [
    {
      source: "/((?!api|_next/static|_next/image|favicon.ico).*)",
      missing: [
        { type: "header", key: "next-router-prefetch" },
        { type: "header", key: "purpose", value: "prefetch" },
      ],
    },
  ],
}
