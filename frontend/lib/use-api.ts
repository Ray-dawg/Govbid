"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import { ApiError } from "./api"

export interface QueryState<T> {
  data: T | null
  error: ApiError | null
  /** true only for the first load; a refresh keeps showing the previous data */
  loading: boolean
  refreshing: boolean
  reload: () => Promise<void>
}

/**
 * Load something from the API and keep it fresh.
 *
 * * A reload keeps the previous data on screen (no flash of empty) and shows the error alongside it, so a
 *   failed refresh never silently replaces good data with nothing, and never leaves stale data looking fine.
 * * Answers that arrive out of order are dropped: only the latest request may set the state.
 * * ``pollMs`` re-asks on a timer while the tab is visible.
 */
export function useQuery<T>(
  fetcher: () => Promise<T>,
  deps: unknown[],
  opts: { pollMs?: number; enabled?: boolean } = {},
): QueryState<T> {
  const { pollMs, enabled = true } = opts
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<ApiError | null>(null)
  const [loading, setLoading] = useState(enabled)
  const [refreshing, setRefreshing] = useState(false)
  const latest = useRef(0)
  const fetchRef = useRef(fetcher)
  useEffect(() => {
    fetchRef.current = fetcher
  })

  const run = useCallback(async (first: boolean) => {
    const id = ++latest.current
    if (first) setLoading(true)
    else setRefreshing(true)
    try {
      const result = await fetchRef.current()
      if (id !== latest.current) return
      setData(result)
      setError(null)
    } catch (e) {
      if (id !== latest.current) return
      setError(e instanceof ApiError ? e : new ApiError(0, e instanceof Error ? e.message : "Something went wrong."))
    } finally {
      if (id === latest.current) {
        setLoading(false)
        setRefreshing(false)
      }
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

  useEffect(() => {
    if (!enabled || !pollMs) return
    const t = setInterval(() => {
      if (document.visibilityState === "visible") void run(false)
    }, pollMs)
    return () => clearInterval(t)
  }, [enabled, pollMs, run])

  const reload = useCallback(() => run(false), [run])
  return { data, error, loading, refreshing, reload }
}

export interface ActionState<A extends unknown[], R> {
  run: (...args: A) => Promise<R | undefined>
  busy: boolean
  error: ApiError | null
  clear: () => void
}

/** Run a write (approve, save, verify...). Reports busy and the server's own explanation if it fails. */
export function useAction<A extends unknown[], R>(fn: (...args: A) => Promise<R>): ActionState<A, R> {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<ApiError | null>(null)
  const fnRef = useRef(fn)
  useEffect(() => {
    fnRef.current = fn
  })
  const run = useCallback(async (...args: A) => {
    setBusy(true)
    setError(null)
    try {
      return await fnRef.current(...args)
    } catch (e) {
      setError(e instanceof ApiError ? e : new ApiError(0, e instanceof Error ? e.message : "Something went wrong."))
      return undefined
    } finally {
      setBusy(false)
    }
  }, [])
  const clear = useCallback(() => setError(null), [])
  return { run, busy, error, clear }
}
