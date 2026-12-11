import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'

/**
 * What the page on screen offers the phone shell (11 Dec 2026 mobile mockup):
 * its search, shown as the header's search icon, and its refresh, run by
 * pull-to-refresh. A page registers both with `useMobilePage`; the shell reads
 * them with `useMobilePageState`. Nothing here is drawn above 767px.
 *
 * The page keeps owning its search text and its loading: the shell only shows
 * them, so a query survives the header search opening and closing, and
 * resizing between phone and desktop changes nothing a page holds.
 */
const MobilePageContext = createContext(null)

export function MobilePageProvider({ children }) {
  const [search, setSearch] = useState(null)
  const [hasRefresh, setHasRefresh] = useState(false)
  const refreshRef = useRef(null)
  // Stable, so a page's registration effects run once per page, not on every
  // keystroke that changes the search shown in the header.
  const setRefresh = useCallback(fn => { refreshRef.current = fn; setHasRefresh(Boolean(fn)) }, [])
  const refresh = useCallback(() => refreshRef.current?.(), [])
  const value = useMemo(() => ({
    search,
    hasRefresh,
    refresh,
    setSearch,
    setRefresh,
  }), [search, hasRefresh, refresh, setRefresh])
  return <MobilePageContext.Provider value={value}>{children}</MobilePageContext.Provider>
}

/** The shell's view of the page on screen: { search, hasRefresh, refresh }. */
export function useMobilePageState() {
  return useContext(MobilePageContext) || { search: null, hasRefresh: false, refresh: () => {} }
}

/**
 * Register a page's search and refresh with the phone shell.
 *
 *   useMobilePage({
 *     search: { value, onChange, placeholder, label },   // optional
 *     onRefresh,                                         // optional; may return a promise
 *   })
 *
 * Safe outside the provider (tests render pages alone): it does nothing.
 */
export function useMobilePage({ search = null, onRefresh = null } = {}) {
  const context = useContext(MobilePageContext)
  const onChangeRef = useRef(search?.onChange)
  onChangeRef.current = search?.onChange
  const refreshRef = useRef(onRefresh)
  refreshRef.current = onRefresh
  const setSearch = context?.setSearch
  const setRefresh = context?.setRefresh
  const searchValue = search ? String(search.value ?? '') : null
  const placeholder = search?.placeholder || 'Search'
  const label = search?.label || placeholder

  useEffect(() => {
    if (!setSearch) return undefined
    if (searchValue === null) {
      setSearch(null)
      return undefined
    }
    setSearch({ value: searchValue, placeholder, label, onChange: next => onChangeRef.current?.(next) })
    return undefined
  }, [setSearch, searchValue, placeholder, label])

  const wantsRefresh = Boolean(onRefresh)
  useEffect(() => {
    if (!setRefresh) return undefined
    setRefresh(wantsRefresh ? () => refreshRef.current?.() : null)
    return undefined
  }, [setRefresh, wantsRefresh])

  // Leaving the page takes its search and refresh with it.
  useEffect(() => () => {
    setSearch?.(null)
    setRefresh?.(null)
  }, [setSearch, setRefresh])
}
