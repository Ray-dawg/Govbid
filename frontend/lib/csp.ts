/**
 * The page's Content-Security-Policy, built fresh for every request around a one-time nonce.
 *
 * Scripts: only the page's own scripts, and only those carrying this request's nonce (Next puts the nonce on the
 * scripts it emits when it can read it from the request's CSP header, see proxy.ts). There is no 'unsafe-inline'
 * for scripts anywhere, in production or development, so a script injected into the page's HTML does not run.
 * Development adds 'unsafe-eval' (React's debugging needs it) and the hot-reload socket, nothing else.
 *
 * Styles keep 'unsafe-inline': React writes inline style attributes and the component library injects style
 * elements, and a style cannot run code. If that is ever tightened, it is a change to this one function.
 */
export function buildCsp(nonce: string, dev: boolean): string {
  return [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${dev ? " 'unsafe-eval'" : ""}`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    `connect-src 'self'${dev ? " ws: wss:" : ""}`,
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; ")
}

/** A fresh, unguessable nonce: 128 random bits, base64. Never reused between requests. */
export function newNonce(): string {
  const bytes = new Uint8Array(16)
  crypto.getRandomValues(bytes)
  let binary = ""
  for (const b of bytes) binary += String.fromCharCode(b)
  return btoa(binary)
}
