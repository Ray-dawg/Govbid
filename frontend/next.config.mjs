/** @type {import('next').NextConfig} */

// The browser only ever talks to this app's own origin. Requests to /api/... are forwarded to the GovBid
// API, so there is no cross-origin traffic and nothing to configure in CORS. Set API_BASE_URL to wherever
// the API runs (default: the local development stack on port 8000).
const API_BASE_URL = (process.env.API_BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '')

// The Content-Security-Policy is NOT set here. It carries a one-time nonce, so proxy.ts builds it fresh for every
// page request (lib/csp.ts). These are the headers that do not change from one request to the next.
const securityHeaders = [
  { key: 'X-Frame-Options', value: 'DENY' },
  { key: 'X-Content-Type-Options', value: 'nosniff' },
  { key: 'Referrer-Policy', value: 'no-referrer' },
  { key: 'Permissions-Policy', value: 'camera=(), microphone=(), geolocation=(), payment=()' },
  { key: 'Cross-Origin-Opener-Policy', value: 'same-origin' },
]

const nextConfig = {
  // Type errors fail the build. (The prototype this replaced switched that off.)
  images: {
    unoptimized: true,
  },
  poweredByHeader: false,
  async headers() {
    return [{ source: '/:path*', headers: securityHeaders }]
  },
  async rewrites() {
    return [{ source: '/api/:path*', destination: `${API_BASE_URL}/api/:path*` }]
  },
}

export default nextConfig
