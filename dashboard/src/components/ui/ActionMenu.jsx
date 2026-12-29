import React, { useEffect, useId, useRef, useState } from 'react'
import { Icon } from './Icon.jsx'
import './commonActions.css'

/**
 * The common ••• menu: a page's less-used actions behind one button (the
 * Candidates toolbar's More actions, the phone section bar's quick views, a
 * download's formats). It closes on a pick, on Escape (focus back on its
 * button) and on a tap anywhere else, and focuses its first item on opening.
 *
 *   items   [{ key|id, label, onSelect, icon?, checked?, disabled?, danger?, ariaLabel?, title? }]
 *           falsy entries are skipped; with nothing to offer it draws nothing.
 *           `checked` (true/false) makes the item a checkbox item.
 *   label   the button's name and the menu's ('More actions')
 *   icon    the button's icon ('more-vertical'); `trigger` replaces the icon
 *           with content of its own (e.g. "Download ▾")
 *   classes { wrap, button, buttonOpen, menu, item, itemChecked } to keep a
 *           page's own look; the defaults are the Candidates toolbar's.
 */
const DEFAULT_CLASSES = {
  wrap: 'cand-more',
  button: 'cand-bar__more',
  buttonOpen: 'cand-bar__more--open',
  menu: 'cand-more__menu',
  item: 'cand-more__item',
  itemChecked: 'cand-more__item--checked',
}

export function ActionMenu({
  items = [],
  label = 'More actions',
  icon = 'more-vertical',
  iconSize = 18,
  iconStrokeWidth,
  iconClassName,
  trigger,
  title,
  disabled = false,
  classes: given = {},
  onOpenChange,
}) {
  const classes = { ...DEFAULT_CLASSES, ...given }
  const [open, setOpenState] = useState(false)
  const wrapRef = useRef(null)
  const buttonRef = useRef(null)
  const menuId = useId()
  const shown = items.filter(Boolean)
  const setOpen = next => {
    setOpenState(next)
    onOpenChange?.(next)
  }

  useEffect(() => {
    if (!open) return undefined
    const onDown = event => {
      if (wrapRef.current && !wrapRef.current.contains(event.target)) setOpen(false)
    }
    const onKey = event => {
      if (event.key === 'Escape') {
        event.preventDefault()
        setOpen(false)
        buttonRef.current?.focus()
      }
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('touchstart', onDown)
    document.addEventListener('keydown', onKey)
    wrapRef.current?.querySelector('[role="menuitemcheckbox"]:not(:disabled), [role="menuitem"]:not(:disabled)')?.focus()
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('touchstart', onDown)
      document.removeEventListener('keydown', onKey)
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  // A menu whose button is switched off while open closes: what it offered
  // may no longer hold (a download's counts under new filters).
  useEffect(() => { if (disabled && open) setOpen(false) }, [disabled]) // eslint-disable-line react-hooks/exhaustive-deps

  if (!shown.length) return null
  return (
    <div className={['ui-action-menu', classes.wrap].filter(Boolean).join(' ')} ref={wrapRef}>
      <button
        ref={buttonRef}
        type="button"
        className={[classes.button, open ? classes.buttonOpen : ''].filter(Boolean).join(' ')}
        aria-label={trigger ? undefined : label}
        aria-haspopup="menu"
        aria-expanded={open && !disabled}
        aria-controls={open ? menuId : undefined}
        title={title ?? (trigger ? undefined : label)}
        disabled={disabled}
        onClick={() => setOpen(!open)}
      >
        {trigger || <Icon name={icon} size={iconSize} strokeWidth={iconStrokeWidth} className={iconClassName} />}
      </button>
      {open && !disabled && (
        <div className={['ui-action-menu__menu', classes.menu].filter(Boolean).join(' ')} id={menuId} role="menu" aria-label={label}>
          {shown.map(item => {
            const checkable = item.checked !== undefined
            return (
              <button
                key={item.key ?? item.id}
                type="button"
                role={checkable ? 'menuitemcheckbox' : 'menuitem'}
                aria-checked={checkable ? Boolean(item.checked) : undefined}
                className={[classes.item, item.checked ? classes.itemChecked : '', item.danger ? 'ui-action-menu__item--danger' : ''].filter(Boolean).join(' ')}
                aria-label={item.ariaLabel}
                title={item.title}
                disabled={item.disabled}
                onClick={() => {
                  setOpen(false)
                  item.onSelect?.()
                }}
              >
                {item.prefix}
                {item.icon && <Icon name={item.icon} size={15} />}
                <span>{item.label}</span>
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}

export default ActionMenu
