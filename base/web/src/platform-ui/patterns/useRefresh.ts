import { useContext, useEffect, useRef, useState } from 'react'
import { hashKey, onlineManager, useQueryClient, type QueryKey } from '@tanstack/react-query'
import { beforePeriod } from '../primitives/format'
import { RecordSheetHostContext } from './recordSheetHost'
import { changed, describeDiff, describeRecordChange, diffRows, type Key } from './refreshDiff'
import { createNoticeStore, type NoticeStore, type NoticeTone } from './notices'
import { PAGE_ACTIVITY_OPTIONS, usePageActive, usePageRefreshTick } from './pageActivity'

// THE one way to refresh what a user sees (the user, 2026-11-03: one reusable
// refresh). A click, an auto-refresh tick, a record sheet's refresh, and the
// incidental fetches (the window focus, an action's invalidation) all end in
// the same place: every arrival of the query's data is compared with the last
// one here, and the result is one message, one highlight and one busy state.
// A click and a tick look the same (the bar and the spin at once, ≥ 600 ms,
// then "Up to date: no changes" or "1 new · 2 updated"); an incidental fetch
// speaks only when something changed. Features never call refetch() themselves
// (ESLint).

/** What a refresh found: words (null: nothing changed) and the rows to highlight. */
export interface Comparison { text: string | null; highlight?: Key[] }

export interface RefreshState {
  /** The user's Refresh (and Try again). */
  refresh: () => Promise<void>
  /** A visible refresh is running (a click or a tick): the bar and the spin, ≥ 600 ms. */
  busy: boolean
  /** Any fetch is running (incidental ones too: the bar after 200 ms). */
  fetching: boolean
  /** Where it reports (the list's or the sheet's status row): Updating…, what changed, a failure. */
  notices: NoticeStore
  highlight: ReadonlySet<Key>
  updatedAt: number
  /** Auto-refresh, in seconds (0: off). */
  auto: number
  /** Present where the user chooses the interval (a list); a record sheet follows its list. */
  setAuto?: (seconds: number) => void
  /** Counts the auto-refresh ticks (a list gives it to its open record's sheet). */
  tick: number
}

interface QueryLike<D> {
  data: D | undefined
  dataUpdatedAt: number
  isFetching: boolean
  refetch: () => Promise<{ isError: boolean }>
}

export interface RefreshOptions<D> {
  /** The query's key: its arrivals are watched in the cache. */
  queryKey: QueryKey
  /** How two arrivals differ (compareRows for a list page, compareRecord for one record). */
  compare: (before: D, after: D) => Comparison
  /** What a visible refresh says when nothing changed. */
  noChange?: string
  /** A number: auto-refresh every so many seconds (0 off), with setAuto. 'follow': tick with the list
   *  that opened this record (its RecordSheetHost). */
  auto?: number | 'follow'
  setAuto?: (seconds: number) => void
  /** The scope it reports into (a ListPage passes its own); else one of its own (a record sheet shows it). */
  notices?: NoticeStore
  /** Other reads of the same record, read again with it (an item: its details beside its stock). */
  also?: { refetch: () => Promise<{ isError: boolean }> }[]
}

const MIN_BUSY = 600
const LIT = 2000

/** A list page's rows ({ items, total }), by key; the total tells new rows beyond the page. */
export const compareRows = <R,>(key: (row: R) => Key) =>
  (before: { items: R[]; total: number }, after: { items: R[]; total: number }): Comparison => {
    const d = diffRows(before.items, after.items, key, { before: before.total, after: after.total })
    return { text: describeDiff(d), highlight: changed(d) ? [...d.added, ...d.updated] : [] }
  }

/** One record: the top-level fields that changed ("Updated: status, lines"). */
export const compareRecord = (before: unknown, after: unknown): Comparison => {
  const what = describeRecordChange(before as Record<string, unknown>, after as Record<string, unknown>, {}, {})
  return { text: what ? `Updated: ${what}` : null }
}

export function useRefresh<D>(query: QueryLike<D>, opts: RefreshOptions<D>): RefreshState {
  const qc = useQueryClient()
  const host = useContext(RecordSheetHostContext)
  const hash = hashKey(opts.queryKey)
  const [busy, setBusy] = useState(false)
  const [ownNotices] = useState(createNoticeStore)
  const notices = opts.notices ?? ownNotices
  const [highlight, setHighlight] = useState<ReadonlySet<Key>>(new Set())
  const [tick, setTick] = useState(0)
  const asking = useRef<'visible' | null>(null)
  const last = useRef<{ hash: string; data: D } | null>(null)
  const timers = useRef<{ lit?: ReturnType<typeof setTimeout> }>({})
  const latest = useRef(opts)
  useEffect(() => { latest.current = opts })
  useEffect(() => () => { clearTimeout(timers.current.lit) }, [])
  // Every refresh notice has the key 'refresh': the next one replaces it, and one that works clears a failure.
  const say = (tone: NoticeTone, text: string) => notices.notify({ key: 'refresh', tone, text })
  const sayRef = useRef(say)
  useEffect(() => { sayRef.current = say })

  // Every arrival of this query's data, whoever asked: compared with the last one.
  useEffect(() => {
    const cached = qc.getQueryCache().get(hash)?.state.data as D | undefined
    last.current = cached === undefined ? null : { hash, data: cached }  // a query seen before: its data is the baseline
    return qc.getQueryCache().subscribe((e) => {
      if (e.query.queryHash !== hash || e.type !== 'updated' || e.action.type !== 'success') return
      const data = e.query.state.data as D
      const prev = last.current
      last.current = { hash, data }
      const visible = asking.current === 'visible'
      asking.current = null
      if (!prev || prev.hash !== hash) return  // the first page of a query: nothing to compare
      const c = latest.current.compare(prev.data, data)
      if (visible) sayRef.current(c.text ? 'success' : 'info', c.text ?? latest.current.noChange ?? 'Up to date: no changes')
      else if (c.text) sayRef.current('info', c.text)  // incidental: only when something changed
      if (c.highlight?.length) {
        setHighlight(new Set(c.highlight))
        clearTimeout(timers.current.lit)
        timers.current.lit = setTimeout(() => setHighlight(new Set()), LIT)
      }
    })
  }, [qc, hash])

  // A visible refresh: a click or a tick. The bar and the spin at once, for ≥ 600 ms.
  const refresh = async () => {
    asking.current = 'visible'
    setBusy(true)
    notices.notify({ key: 'refresh', tone: 'info', text: 'Updating…', sticky: true })
    const started = Date.now()
    try {
      // Offline (UX round 4 M3): TanStack pauses the read until the network is back, so the spinner would turn for ever.
      // Stop, say since when the rows are, and read again on reconnect.
      const reads = Promise.all([query.refetch(), ...(opts.also ?? []).map((q) => q.refetch())])
      const offline = untilOffline()
      const outcome = await Promise.race([reads, offline.promise]).finally(offline.cancel)
      if (outcome === OFFLINE) {
        asking.current = null
        waitingForNetwork.current = true
        const at = query.dataUpdatedAt ? new Date(query.dataUpdatedAt).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : null
        notices.notify({ key: 'refresh', tone: 'error', sticky: true,
          text: at ? `You're offline. Showing what was loaded at ${beforePeriod(at)}.` : "You're offline. Nothing could be loaded yet." })
        return
      }
      const [r, ...more] = outcome
      if (r.isError || more.some((m) => m.isError)) {
        asking.current = null
        notices.notify({ key: 'refresh', tone: 'error', text: 'Refresh failed', action: { label: 'Try again', onClick: () => { void refreshRef.current() } } })
      }
    } finally {
      await new Promise((ok) => setTimeout(ok, Math.max(0, MIN_BUSY - (Date.now() - started))))
      setBusy(false)
    }
  }
  const refreshRef = useRef(refresh)
  useEffect(() => { refreshRef.current = refresh })
  // Back online after a refresh that found the network gone: read again, visibly (its result replaces the offline line).
  const waitingForNetwork = useRef(false)
  useEffect(() => onlineManager.subscribe((online) => {
    if (online && waitingForNetwork.current) { waitingForNetwork.current = false; void refreshRef.current() }
  }), [])
  // The page's own Refresh (its app tab's menu): every list and record on it reads again, visibly.
  const pageTick = usePageRefreshTick()
  const seenTick = useRef(pageTick)
  useEffect(() => {
    if (pageTick === seenTick.current) return
    seenTick.current = pageTick
    void refreshRef.current()
  }, [pageTick])

  // Paused while not seen: the browser tab hidden, or the app tab this page lives in not the active one (user 2026-11-26: a
  // kept-alive tab never ticks). Coming back, what is older than PAGE_ACTIVITY_OPTIONS.reReadAfterMs is read again at once —
  // the old rows stay on screen meanwhile, and the status row says what changed, as a Refresh does; fresher, nothing is read.
  const active = usePageActive()
  const [hidden, setHidden] = useState(() => typeof document !== 'undefined' && document.visibilityState === 'hidden')
  useEffect(() => {
    const onVis = () => setHidden(document.visibilityState === 'hidden')
    document.addEventListener('visibilitychange', onVis)
    return () => document.removeEventListener('visibilitychange', onVis)
  }, [])
  const paused = hidden || !active
  const wasPaused = useRef(paused)
  const updatedAt = useRef(query.dataUpdatedAt)
  useEffect(() => { updatedAt.current = query.dataUpdatedAt })
  useEffect(() => {
    const back = wasPaused.current && !paused
    wasPaused.current = paused
    if (back && updatedAt.current && Date.now() - updatedAt.current > PAGE_ACTIVITY_OPTIONS.reReadAfterMs) {
      void refreshRef.current()  // each page and sheet reads its own (no tick: a sheet does not follow its list here too)
    }
  }, [paused])

  // Auto-refresh of its own: a tick every N seconds while it is seen (TanStack's own interval is not used for this).
  const seconds = typeof opts.auto === 'number' ? opts.auto : 0
  useEffect(() => {
    if (!seconds || paused) return
    let t: ReturnType<typeof setTimeout> | undefined
    const plan = (delay: number) => {
      t = setTimeout(async () => {
        setTick((n) => n + 1)
        await refreshRef.current()
        plan(seconds * 1000)
      }, delay)
    }
    plan(seconds * 1000)
    return () => clearTimeout(t)
  }, [seconds, paused])

  // A record sheet follows the list that opened it: the same tick, the same refresh.
  const follow = opts.auto === 'follow' ? (host?.autoTick ?? 0) : 0
  useEffect(() => {
    if (!follow) return
    const t = setTimeout(() => { void refreshRef.current() }, 0)
    return () => clearTimeout(t)
  }, [follow])

  return {
    refresh, busy, fetching: query.isFetching, notices, highlight, updatedAt: query.dataUpdatedAt,
    auto: opts.auto === 'follow' ? (host?.auto ?? 0) : seconds, setAuto: opts.setAuto, tick,
  }
}

const OFFLINE = Symbol('offline')
/** Resolves (OFFLINE) as soon as the network is gone (at once when it already is); `cancel` stops listening. */
function untilOffline(): { promise: Promise<typeof OFFLINE>; cancel: () => void } {
  let off = () => {}
  const promise = new Promise<typeof OFFLINE>((done) => {
    if (!onlineManager.isOnline()) { done(OFFLINE); return }
    off = onlineManager.subscribe((online) => { if (!online) done(OFFLINE) })
  })
  return { promise, cancel: () => off() }
}
