/**
 * The unread mail count, shared between the Mail Alerts page and the sidebar.
 *
 * The sidebar cannot poll for this on its own without lagging behind the page:
 * marking a mail read is a local action whose result the server only reports
 * on the next fetch. So the page publishes the count it already knows, and the
 * sidebar listens. A fetch on mount and on each mail event that can change the
 * count covers the cases the page is not open for — a mail arriving, or another tab.
 */
import { useEffect, useState } from 'react'
import { subscribeMailEvents } from './mailEventStream.js'

const EVENT = 'teleautomation:mail-unread'
const API = import.meta.env?.VITE_API_BASE || ''

/** Announce a freshly known unread count to anything showing it. */
export function publishMailUnread(count) {
  const value = Math.max(0, Number(count) || 0)
  window.dispatchEvent(new CustomEvent(EVENT, { detail: { unread: value } }))
}

/** Events after which the counts can differ; the Mail Alerts page reloads on the same set. */
const SUMMARY_EVENTS = new Set([
  'notification_created', 'notification_updated', 'important_mail_detected', 'mail_retry_pending', 'connected',
])

export function changesMailSummary(payload) {
  return SUMMARY_EVENTS.has(payload?.event)
}

let inflight = null

/** `since` for a component's first read: any read already on its way will do. */
export const MOUNTED = 0

/**
 * The Mail Alerts summary, one request at a time for the whole tab.
 *
 * The sidebar, the page and the bell all react to the same mail event and
 * used to send a request each. A request already on its way is shared, but only
 * one that started at or after `since`: a read that left before the change it
 * is meant to show (a mail marked read, an event that just arrived) would bring
 * back the old count.
 *
 * `since` defaults to now, which suits a read after a local change. Two callers
 * reacting to the same thing must pass the same moment, or the second, a
 * millisecond later, sends its own request: on opening a page the sidebar and
 * the submenu badges did exactly that (Phase 3). A first read on mount passes
 * MOUNTED (nothing has changed since a read already on its way left), and a
 * reaction to a mail event passes the event's arrival time.
 */
export function fetchMailSummary({ since = Date.now() } = {}) {
  if (inflight && inflight.startedAt >= since) return inflight.promise
  const entry = { startedAt: Date.now(), promise: null }
  entry.promise = fetch(`${API}/api/mail-monitoring/summary`, {
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
  }).then(async response => {
    const body = await response.json().catch(() => ({}))
    if (!response.ok) throw new Error(body?.detail || 'summary unavailable')
    return body
  })
  inflight = entry
  entry.promise.then(
    () => { if (inflight === entry) inflight = null },
    () => { if (inflight === entry) inflight = null },
  )
  return entry.promise
}

const CATEGORY_EVENT = 'teleautomation:mail-category-unread'
const categoryCounts = summary => ({
  selection: Math.max(0, Number(summary?.selection_unread) || 0),
  interview: Math.max(0, Number(summary?.interview_unread) || 0),
})

/** Announce freshly known per-category unread counts (Selection / Interview Related). */
export function publishMailCategoryUnread(summary) {
  if (!summary || !('selection_unread' in summary)) return
  window.dispatchEvent(new CustomEvent(CATEGORY_EVENT, { detail: categoryCounts(summary) }))
}

/**
 * Unread Selection Related and Interview Related alerts, for the two Mail
 * Alerts submenu badges. Same sources and failure rule as useMailUnreadCount.
 */
export function useMailCategoryUnread() {
  const [counts, setCounts] = useState({ selection: 0, interview: 0 })
  useEffect(() => {
    let live = true
    const refresh = since => {
      fetchMailSummary({ since })
        .then(body => { if (live) setCounts(categoryCounts(body?.summary)) })
        .catch(() => { /* keep the last known counts */ })
    }
    refresh(MOUNTED)
    const onPublished = event => { if (live && event?.detail) setCounts(event.detail) }
    window.addEventListener(CATEGORY_EVENT, onPublished)
    const unsubscribe = subscribeMailEvents((payload, meta) => {
      if (!changesMailSummary(payload)) return
      // The stream's greeting carries the summary itself. Reading it again
      // here was the second summary request every page sent on opening,
      // racing the first (Phase 4, 12 Dec 2026).
      if (payload.event === 'connected' && payload.summary) {
        if (live) setCounts(categoryCounts(payload.summary))
        return
      }
      refresh(meta?.at)
    })
    return () => {
      live = false
      window.removeEventListener(CATEGORY_EVENT, onPublished)
      unsubscribe?.()
    }
  }, [])
  return counts
}

export async function fetchMailUnread(options) {
  const body = await fetchMailSummary(options)
  return Math.max(0, Number(body?.summary?.unread) || 0)
}

/**
 * Current unread count, 0 until something says otherwise.
 *
 * Never throws and never renders an error: a sidebar badge is not worth
 * breaking the shell over, so a failed read simply leaves the last known
 * count in place.
 */
export function useMailUnreadCount() {
  const [unread, setUnread] = useState(0)

  useEffect(() => {
    let live = true
    const refresh = since => {
      fetchMailUnread({ since })
        .then(count => { if (live) setUnread(count) })
        .catch(() => { /* keep the last known count */ })
    }
    refresh(MOUNTED)

    // The page publishes after every read/unread toggle, so the badge moves
    // with the click rather than on the next poll.
    const onPublished = event => {
      if (!live) return
      const value = Number(event?.detail?.unread)
      if (Number.isFinite(value)) setUnread(Math.max(0, value))
    }
    window.addEventListener(EVENT, onPublished)
    // Only what can change the count: keep-alives, sync progress and the AI
    // pipeline's own steps never do, and each one used to cost a request.
    const unsubscribe = subscribeMailEvents((payload, meta) => {
      if (!changesMailSummary(payload)) return
      if (payload.event === 'connected' && payload.summary) {
        if (live) setUnread(Math.max(0, Number(payload.summary.unread) || 0))
        return
      }
      refresh(meta?.at)
    })

    return () => {
      live = false
      window.removeEventListener(EVENT, onPublished)
      unsubscribe?.()
    }
  }, [])

  return unread
}
