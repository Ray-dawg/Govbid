/** @type {import('next').NextConfig} */

// The browser only ever talks to this app's own origin. Requests to /api/... are forwarded to the GovBid
// API, so there is no cross-origin traffic and nothing to configure in CORS. Set API_BASE_URL to wherever
// the API runs (default: the local development stack on port 8000).
const API_BASE_URL = (process.env.API_BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '')

const nextConfig = {
  images: {
    unoptimized: true,
  },
  async rewrites() {
    return [{ source: '/api/:path*', destination: `${API_BASE_URL}/api/:path*` }]
  },
}

export default nextConfig
