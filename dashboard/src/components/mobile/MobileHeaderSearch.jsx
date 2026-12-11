import React, { useEffect, useRef, useState } from 'react'
import { Icon } from '../ui/Icon.jsx'

/**
 * The header's search on a phone (11 Dec 2026 mockup): an icon that opens a
 * search bar over the header -- back arrow, the field (focused, with the
 * keyboard's Search key), a clear button while it holds text, and Cancel.
 *
 * Back closes the bar and keeps the search; Cancel clears it and closes, as
 * the iOS and Android search bars do. The text is the page's own (`search`
 * from `useMobilePage`), so the page filters as it always has.
 */
export function MobileHeaderSearch({ search, open, onOpenChange }) {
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

  useEffect(() => {
    if (open) inputRef.current?.focus()
  }, [open])

  useEffect(() => {
    if (!open) return undefined
    const onKey = event => {
      if (event.key === 'Escape') onOpenChange(false)
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, onOpenChange])

  if (!search) return null
  const active = Boolean(external.trim())

  if (!open) {
    return (
      <button
        type="button"
        className={`m-header-icon m-header-search-toggle${active ? ' m-header-icon--active' : ''}`}
        aria-label={active ? `${search.label} (searching "${external.trim()}")` : search.label}
        onClick={() => onOpenChange(true)}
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
      <button type="button" className="m-header-icon" aria-label="Close search" onClick={() => onOpenChange(false)}>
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
        onClick={() => { change(''); onOpenChange(false) }}
      >
        Cancel
      </button>
    </form>
  )
}
