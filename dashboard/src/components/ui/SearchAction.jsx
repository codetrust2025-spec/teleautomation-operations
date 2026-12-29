import React, { useCallback, useEffect, useRef, useState } from 'react'
import { Icon } from './Icon.jsx'
import { useMobilePageState } from '../mobile/MobilePage.jsx'

/**
 * The common search action: Daily Ops' header search (11 Dec 2026 mockup),
 * for every page that has something to search.
 *
 * An icon that opens a search bar over the header -- back arrow, the field
 * (focused, with the keyboard's Search key), a clear button while it holds
 * text, and Cancel. Back (or Escape) closes the bar and keeps the search;
 * Cancel clears it and closes, as the iOS and Android search bars do. While a
 * search is in force the closed icon is lit and carries a dot.
 *
 * What it searches is the page's own search:
 *   - `search` given: { value, onChange, placeholder, label };
 *   - `search` left out: whatever the page on screen registered with
 *     `useMobilePage({ search })`, so it always searches the data of the page
 *     it is on, and the page filters exactly as it always has.
 * With no search (a page with nothing to search) it draws nothing.
 *
 * `open` / `onOpenChange` make the bar controlled (the shell closes it on a
 * page change); without them it keeps its own state.
 */
export function SearchAction({ search: given, open: openProp, onOpenChange }) {
  const page = useMobilePageState()
  const search = given === undefined ? page.search : given
  const [ownOpen, setOwnOpen] = useState(false)
  const controlled = openProp !== undefined
  const open = controlled ? Boolean(openProp) : ownOpen
  const setOpen = useCallback(next => {
    if (!controlled) setOwnOpen(next)
    onOpenChange?.(next)
  }, [controlled, onOpenChange])

  const inputRef = useRef(null)
  // The field keeps its own text: the page's copy reaches the header a render
  // later, and a controlled input fed only by it dropped letters typed fast.
  // The page's value wins whenever it changes for any other reason (a reset,
  // a filter that clears the search), never for an echo of what was typed.
  const external = search ? search.value : ''
  const [draft, setDraft] = useState(external)
  const sent = useRef(new Set())
  useEffect(() => {
    if (external === draft) { sent.current.clear(); return }
    if (sent.current.has(external)) return
    sent.current.clear()
    setDraft(external)
  }, [external])
  const change = next => {
    setDraft(next)
    sent.current.add(next)
    search.onChange(next)
  }

  // A page that stops offering a search takes an open bar with it.
  const hasSearch = Boolean(search)
  useEffect(() => {
    if (!hasSearch && !controlled) setOwnOpen(false)
  }, [hasSearch, controlled])

  useEffect(() => {
    if (open) inputRef.current?.focus()
  }, [open])

  useEffect(() => {
    if (!open) return undefined
    const onKey = event => {
      if (event.key === 'Escape') setOpen(false)
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, setOpen])

  if (!search) return null
  const active = Boolean(external.trim())

  if (!open) {
    return (
      <button
        type="button"
        className={`m-header-icon m-header-search-toggle${active ? ' m-header-icon--active' : ''}`}
        aria-label={active ? `${search.label} (searching "${external.trim()}")` : search.label}
        onClick={() => setOpen(true)}
      >
        <Icon name="search" size={21} strokeWidth={2} />
        {active && <span className="m-header-icon__dot" aria-hidden="true" />}
      </button>
    )
  }

  return (
    <form
      className="m-search-bar"
      role="search"
      onSubmit={event => { event.preventDefault(); inputRef.current?.blur() }}
    >
      <button type="button" className="m-header-icon" aria-label="Close search" onClick={() => setOpen(false)}>
        <Icon name="arrow-left" size={21} strokeWidth={2} />
      </button>
      <label className="m-search-bar__field">
        <Icon name="search" size={16} strokeWidth={2} aria-hidden="true" />
        <input
          ref={inputRef}
          type="search"
          enterKeyHint="search"
          autoComplete="off"
          autoCorrect="off"
          autoCapitalize="none"
          spellCheck={false}
          aria-label={search.label}
          placeholder={search.placeholder}
          value={draft}
          onChange={event => change(event.target.value)}
        />
        {draft && (
          <button
            type="button"
            className="m-search-bar__clear"
            aria-label="Clear search"
            onClick={() => { change(''); inputRef.current?.focus() }}
          >
            <Icon name="x" size={14} strokeWidth={2.4} />
          </button>
        )}
      </label>
      <button
        type="button"
        className="m-search-bar__cancel"
        onClick={() => { change(''); setOpen(false) }}
      >
        Cancel
      </button>
    </form>
  )
}
