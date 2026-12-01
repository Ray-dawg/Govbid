/** @type {import('next').NextConfig} */

// The browser only ever talks to this app's own origin. Requests to /api/... are forwarded to the GovBid
// API, so there is no cross-origin traffic and nothing to configure in CORS. Set API_BASE_URL to wherever
// the API runs (default: the local development stack on port 8000).
const API_BASE_URL = (process.env.API_BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '')

const isDev = process.env.NODE_ENV !== 'production'

// The session is an HttpOnly cookie (script cannot read it) and changes carry a CSRF header, so script injection
// is still the threat that matters: the policy
// below lets the page load only its own scripts and talk only to its own origin. ('unsafe-inline' is what
// Next's own bootstrap scripts need; a nonce-based policy is a Phase 10 item. Development adds what hot
// reloading needs and nothing else.)
const csp = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${isDev ? " 'unsafe-eval'" : ''}`,
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob:",
  "font-src 'self' data:",
  `connect-src 'self'${isDev ? ' ws: wss:' : ''}`,
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "frame-ancestors 'none'",
].join('; ')

const securityHeaders = [
  { key: 'Content-Security-Policy', value: csp },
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
