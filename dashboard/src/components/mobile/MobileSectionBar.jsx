import React, { useEffect, useId, useRef, useState } from 'react'
import { Icon } from '../ui/Icon.jsx'

/**
 * The bar above a list on a phone (11 Dec 2026 mockup): what the list is and
 * how many it holds, when it was last read, then three icon buttons --
 * refresh, filters (with the number in use) and a ⋮ menu of quick views.
 *
 *   title, count       "Upcoming interviews" (2)
 *   updated            "Updated 10:58 pm", or nothing
 *   onRefresh, refreshing
 *   onFilters, filterCount, filtersOpen
 *   menu               [{ id, label, onSelect, checked?, disabled? }] (optional)
 *
 * Every button is 44px square, the touch target iOS and Android ask for.
 */
export function MobileSectionBar({
  title,
  count,
  updated,
  onRefresh,
  refreshing = false,
  onFilters,
  filterCount = 0,
  filtersOpen = false,
  menu = [],
  menuLabel = 'More options',
}) {
  const [menuOpen, setMenuOpen] = useState(false)
  const wrapRef = useRef(null)
  const menuId = useId()

  useEffect(() => {
    if (!menuOpen) return undefined
    const close = event => {
      if (wrapRef.current && !wrapRef.current.contains(event.target)) setMenuOpen(false)
    }
    const onKey = event => {
      if (event.key === 'Escape') {
        event.preventDefault()
        setMenuOpen(false)
      }
    }
    document.addEventListener('pointerdown', close)
    document.addEventListener('keydown', onKey)
    wrapRef.current?.querySelector('[role="menuitemcheckbox"], [role="menuitem"]')?.focus()
    return () => {
      document.removeEventListener('pointerdown', close)
      document.removeEventListener('keydown', onKey)
    }
  }, [menuOpen])

  return (
    <div className="m-section-bar">
      <div className="m-section-bar__text">
        {/* The title gives way before the count does: a long title ends in
            an ellipsis, the count is always whole. */}
        <h2 className="m-section-bar__title">
          <span className="m-section-bar__title-text">{title}</span>
          {count !== undefined && count !== null && <span className="m-section-bar__count">({count})</span>}
        </h2>
        {updated && <p className="m-section-bar__updated">{updated}</p>}
      </div>
      <div className="m-section-bar__actions">
        {onRefresh && (
          <button
            type="button"
            className={`m-icon-button${refreshing ? ' m-icon-button--busy' : ''}`}
            onClick={onRefresh}
            disabled={refreshing}
            aria-label={refreshing ? 'Updating' : 'Refresh'}
          >
            <Icon name="refresh" size={19} strokeWidth={2.1} />
          </button>
        )}
        {onFilters && (
          <button
            type="button"
            className={`m-icon-button${filterCount > 0 ? ' m-icon-button--active' : ''}`}
            onClick={onFilters}
            aria-haspopup="dialog"
            aria-expanded={filtersOpen}
            aria-label={filterCount > 0 ? `Filters and sort, ${filterCount} in use` : 'Filters and sort'}
          >
            <Icon name="filter" size={19} strokeWidth={2.1} />
            {filterCount > 0 && <span className="m-icon-button__badge" aria-hidden="true">{filterCount}</span>}
          </button>
        )}
        {menu.length > 0 && (
          <div className="m-menu-wrap" ref={wrapRef}>
            <button
              type="button"
              className="m-icon-button m-icon-button--plain"
              aria-label={menuLabel}
              aria-haspopup="menu"
              aria-expanded={menuOpen}
              aria-controls={menuOpen ? menuId : undefined}
              onClick={() => setMenuOpen(open => !open)}
            >
              <Icon name="more-vertical" size={20} strokeWidth={2.2} />
            </button>
            {menuOpen && (
              <div className="m-menu" role="menu" id={menuId} aria-label={menuLabel}>
                {menu.map(item => (
                  <button
                    key={item.id}
                    type="button"
                    className={`m-menu__item${item.checked ? ' m-menu__item--checked' : ''}`}
                    role={item.checked === undefined ? 'menuitem' : 'menuitemcheckbox'}
                    aria-checked={item.checked === undefined ? undefined : item.checked}
                    disabled={item.disabled}
                    onClick={() => { setMenuOpen(false); item.onSelect() }}
                  >
                    <span className="m-menu__check" aria-hidden="true">{item.checked && <Icon name="check" size={15} strokeWidth={2.4} />}</span>
                    <span>{item.label}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
