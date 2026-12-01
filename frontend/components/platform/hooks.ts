"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import { PlatformError } from "@/lib/platform-api"

// Small data hooks for the platform area. They mirror lib/use-api.ts but keep the HTTP status on the error
// (the support screens must tell "no grant" (403) from a real failure) and do not depend on the tenant client.

function asError(e: unknown): PlatformError {
  return e instanceof PlatformError ? e : new PlatformError(0, e instanceof Error ? e.message : "Something went wrong.")
}

export interface PlatformQuery<T> {
  data: T | null
  error: PlatformError | null
  loading: boolean
  reload: () => Promise<void>
}

/** Load something and keep it. A failed reload keeps the last good data and reports the error beside it. */
export function usePlatformQuery<T>(fetcher: () => Promise<T>, deps: unknown[], enabled = true): PlatformQuery<T> {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<PlatformError | null>(null)
  const [loading, setLoading] = useState(enabled)
  const latest = useRef(0)
  const fetchRef = useRef(fetcher)
  useEffect(() => {
    fetchRef.current = fetcher
  })

  const run = useCallback(async (first: boolean) => {
    const id = ++latest.current
    if (first) setLoading(true)
    try {
      const result = await fetchRef.current()
      if (id !== latest.current) return
      setData(result)
      setError(null)
    } catch (e) {
      if (id !== latest.current) return
      setError(asError(e))
    } finally {
      if (id === latest.current) setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!enabled) {
      setLoading(false)
      return
    }
    setData(null)
    setError(null)
    void run(true)
    const counter = latest
    return () => {
      counter.current++ // anything still in flight belongs to a previous question
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, run, ...deps])

  const reload = useCallback(() => run(false), [run])
  return { data, error, loading, reload }
}

export interface PlatformActionState<A extends unknown[], R> {
  run: (...args: A) => Promise<R | undefined>
  busy: boolean
  error: PlatformError | null
  clear: () => void
}

/**
 * Run one change. While it is in flight a second call is ignored (a double click cannot send twice), and the
 * server's own explanation is kept if it refuses.
 */
export function usePlatformAction<A extends unknown[], R>(fn: (...args: A) => Promise<R>): PlatformActionState<A, R> {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<PlatformError | null>(null)
  const fnRef = useRef(fn)
  const inFlight = useRef(false)
  useEffect(() => {
    fnRef.current = fn
  })
  const run = useCallback(async (...args: A) => {
    if (inFlight.current) return undefined
    inFlight.current = true
    setBusy(true)
    setError(null)
    try {
      return await fnRef.current(...args)
    } catch (e) {
      setError(asError(e))
      return undefined
    } finally {
      inFlight.current = false
      setBusy(false)
    }
  }, [])
  const clear = useCallback(() => setError(null), [])
  return { run, busy, error, clear }
}
