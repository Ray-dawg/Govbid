import fs from "node:fs"
import { chromium, type FullConfig } from "@playwright/test"
import { AUTH_DIR, OTHER_OWNER, OWNER, RELEASER, STAFF, saveSession } from "./helpers"

// Before any spec: sign each account that needs a second factor in ONCE, for real (the password, then a code from its
// authenticator, through the page), and keep the session. The specs that are not about signing in start from that, so
// a one-time code is not needed for every page; the specs that ARE about it (06-second-factor) do it the long way.
export default async function globalSetup(config: FullConfig) {
  // a run starts with no kept session (the record of which one-time codes are spent stays: it is about the server)
  fs.mkdirSync(AUTH_DIR, { recursive: true })
  for (const f of fs.readdirSync(AUTH_DIR)) if (f !== "steps.json") fs.rmSync(`${AUTH_DIR}/${f}`)
  const baseURL = config.projects[0].use.baseURL as string
  const browser = await chromium.launch()
  try {
    for (const email of [OWNER, OTHER_OWNER, RELEASER]) await saveSession(browser, baseURL, email, "app")
    await saveSession(browser, baseURL, STAFF, "platform")
  } finally {
    await browser.close()
  }
}
