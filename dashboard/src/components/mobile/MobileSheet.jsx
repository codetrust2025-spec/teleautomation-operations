import React, { useEffect, useRef } from 'react'
import { createPortal } from 'react-dom'
import { Icon } from '../ui/Icon.jsx'

/**
 * A bottom sheet (11 Dec 2026 mobile mockup: Filters and sort). Slides up over
 * a dimmed page, with a grab handle, a title and close, the content scrolling
 * between them, and an optional footer (Reset / Apply) above the home
 * indicator. Escape, the backdrop and close all dismiss it; the page behind
 * does not scroll while it is open, and focus returns to what opened it.
 *
 * The controls inside keep their own behaviour -- a filter that applies on
 * change still applies on change -- so the sheet only moves where they sit.
 */
export function MobileSheet({ open, title, onClose, children, footer, className = '', labelledBy }) {
  const panelRef = useRef(null)
  const returnFocus = useRef(null)

  useEffect(() => {
    if (!open) return undefined
    returnFocus.current = document.activeElement
    const { overflow } = document.body.style
    document.body.style.overflow = 'hidden'
    panelRef.current?.focus()
    const onKey = event => {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      // A menu open inside the sheet (Profile + Round, the calendar) takes
      // this Escape for itself; the sheet closes on the next one.
      if (panelRef.current?.querySelector('[aria-expanded="true"]')) return
      onClose()
    }
    document.addEventListener('keydown', onKey)
    return () => {
      document.body.style.overflow = overflow
      document.removeEventListener('keydown', onKey)
      const target = returnFocus.current
      if (target && typeof target.focus === 'function' && document.contains(target)) target.focus()
    }
  }, [open, onClose])

  if (!open) return null
  const titleId = labelledBy || 'm-sheet-title'
  return createPortal(
    <div className={`m-sheet-root ${className}`.trim()}>
      <button type="button" className="m-sheet-backdrop" aria-label="Close" tabIndex={-1} onClick={onClose} />
      <div ref={panelRef} className="m-sheet" role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1}>
        <div className="m-sheet__handle" aria-hidden="true" />
        <div className="m-sheet__head">
          <h2 id={titleId} className="m-sheet__title">{title}</h2>
          <button type="button" className="m-sheet__close" aria-label="Close" onClick={onClose}>
            <Icon name="x" size={18} strokeWidth={2.2} />
          </button>
        </div>
        <div className="m-sheet__body">{children}</div>
        {footer && <div className="m-sheet__foot">{footer}</div>}
      </div>
    </div>,
    document.body,
  )
}

/** A titled group inside a sheet: Status, View, ... */
export function MobileSheetSection({ title, children }) {
  return (
    <section className="m-sheet-section">
      {title && <h3 className="m-sheet-section__title">{title}</h3>}
      <div className="m-sheet-section__body">{children}</div>
    </section>
  )
}

/**
 * One-of-many chips (the mockup's Status chips): two to a row, the chosen one
 * ticked. options: [{ value, label, count? }]; `value` is the chosen one.
 */
export function MobileChoiceChips({ label, options, value, onChange }) {
  return (
    <div className="m-chips" role="group" aria-label={label}>
      {options.map(option => {
        const on = option.value === value
        return (
          <button
            key={option.value || 'all'}
            type="button"
            className={`m-chip${on ? ' m-chip--on' : ''}`}
            aria-pressed={on}
            onClick={() => onChange(option.value)}
          >
            {on && <Icon name="check" size={14} strokeWidth={2.4} />}
            <span className="m-chip__label">{option.label}</span>
            {option.count !== undefined && <span className="m-chip__count">{option.count}</span>}
          </button>
        )
      })}
    </div>
  )
}
