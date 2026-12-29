import { useEffect, useRef, useState } from 'react'

const THRESHOLD = 72      // px pulled (after resistance) that triggers a refresh
const MAX_PULL = 110

/**
 * Pull-to-refresh for a page that scrolls the window (phones, 11 Dec 2026).
 *
 * Only a touch that starts with the page at its very top and moves down
 * counts; anything starting inside an open sheet or dialog, or on a control
 * that scrolls sideways, is left alone. Returns { pull, refreshing } for the
 * indicator: `pull` in px (0 when idle), `refreshing` while onRefresh runs.
 */
export function usePullToRefresh(onRefresh, { enabled = true } = {}) {
  const [pull, setPull] = useState(0)
  const [refreshing, setRefreshing] = useState(false)
  const start = useRef(null)
  const pullRef = useRef(0)
  const refreshRef = useRef(onRefresh)
  refreshRef.current = onRefresh

  useEffect(() => {
    if (!enabled) return undefined
    const reset = () => { start.current = null; pullRef.current = 0; setPull(0) }
    const onStart = event => {
      if (event.touches.length !== 1 || window.scrollY > 0) return
      const target = event.target
      if (target?.closest?.('.m-sheet-root, [role="dialog"], [role="menu"], input, textarea, select, .m-bottom-nav')) return
      start.current = { y: event.touches[0].clientY, x: event.touches[0].clientX }
    }
    const onMove = event => {
      if (!start.current) return
      const dy = event.touches[0].clientY - start.current.y
      const dx = Math.abs(event.touches[0].clientX - start.current.x)
      if (dy <= 0 || dx > dy || window.scrollY > 0) {
        if (pullRef.current) reset()
        else start.current = dy <= 0 || dx > dy ? null : start.current
        return
      }
      const resisted = Math.min(MAX_PULL, dy * 0.5)
      pullRef.current = resisted
      setPull(resisted)
    }
    const onEnd = async () => {
      const pulled = pullRef.current
      reset()
      if (pulled < THRESHOLD || !refreshRef.current) return
      setRefreshing(true)
      try {
        await refreshRef.current()
      } finally {
        setRefreshing(false)
      }
    }
    window.addEventListener('touchstart', onStart, { passive: true })
    window.addEventListener('touchmove', onMove, { passive: true })
    window.addEventListener('touchend', onEnd)
    window.addEventListener('touchcancel', reset)
    return () => {
      window.removeEventListener('touchstart', onStart)
      window.removeEventListener('touchmove', onMove)
      window.removeEventListener('touchend', onEnd)
      window.removeEventListener('touchcancel', reset)
    }
  }, [enabled])

  return { pull, refreshing, threshold: THRESHOLD }
}
