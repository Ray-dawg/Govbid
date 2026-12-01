import "@testing-library/jest-dom/vitest"
import { afterEach } from "vitest"
import { cleanup } from "@testing-library/react"

// jsdom has no ResizeObserver; Radix's form-aware checkbox measures itself with one when it sits inside a <form>.
if (typeof globalThis.ResizeObserver === "undefined") {
  globalThis.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
}

afterEach(() => {
  cleanup()
  window.sessionStorage.clear()
  window.localStorage.clear()
  for (const c of document.cookie.split(";")) {
    const name = c.split("=")[0].trim()
    if (name) document.cookie = `${name}=; Max-Age=0; path=/`
  }
})
