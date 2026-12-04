import path from "node:path"
import { defineConfig } from "@playwright/test"

// The browser end-to-end suite. It runs the REAL API (on its own throwaway embedded database, as the unprivileged
// application role, behind row-level security) and the REAL web app (a production build, so the Content-Security-
// Policy and the nonce are exactly what ships). Nothing here can reach anything real: dry-run is on, every budget
// is 0, there is no mailbox, no model key.
//
//   npm run e2e                       builds and starts both, runs the specs, stops both
//   E2E_REUSE=1 npm run e2e           uses a stack that is already running (faster while writing specs)
//   E2E_PYTHON=python3 npm run e2e    the Python that has the backend's requirements (default: the repo's .venv, else `python`)
//
// A person is "owner@..." etc. below; the accounts and their password come from scripts/e2e_stack.py.

const API_PORT = 8765
const WEB_PORT = 3100
const root = path.resolve(__dirname, "..")
const python = process.env.E2E_PYTHON || (process.platform === "win32" ? path.join(root, ".venv", "Scripts", "python.exe") : path.join(root, ".venv", "bin", "python"))
const reuse = !!process.env.E2E_REUSE

export default defineConfig({
  testDir: "./e2e",
  globalSetup: "./e2e/global-setup.ts", // signs the accounts that need a second factor in, once, for real
  fullyParallel: false, // the specs share one database and change it (approvals are decided once)
  workers: 1,
  retries: 0,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: [["list"]],
  use: {
    baseURL: `http://127.0.0.1:${WEB_PORT}`,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { browserName: "chromium" } }],
  webServer: [
    {
      command: `"${python}" scripts/e2e_stack.py --port ${API_PORT}`,
      cwd: root,
      url: `http://127.0.0.1:${API_PORT}/api/health`,
      reuseExistingServer: reuse,
      timeout: 240_000,
      stdout: "pipe",
      stderr: "pipe",
    },
    {
      command: `npm run build && npx next start -p ${WEB_PORT}`,
      cwd: __dirname,
      url: `http://127.0.0.1:${WEB_PORT}/`,
      reuseExistingServer: reuse,
      timeout: 420_000,
      env: { API_BASE_URL: `http://127.0.0.1:${API_PORT}`, NODE_ENV: "production" },
    },
  ],
})
