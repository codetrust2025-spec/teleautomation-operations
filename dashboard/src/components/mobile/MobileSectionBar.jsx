import React from 'react'
import { Icon } from '../ui/Icon.jsx'
import { ActionMenu } from '../ui/ActionMenu.jsx'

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
          <ActionMenu
            label={menuLabel}
            iconSize={20}
            iconStrokeWidth={2.2}
            classes={{ wrap: 'm-menu-wrap', button: 'm-icon-button m-icon-button--plain', buttonOpen: '', menu: 'm-menu', item: 'm-menu__item', itemChecked: 'm-menu__item--checked' }}
            items={menu.map(item => ({
              ...item,
              key: item.id,
              prefix: <span className="m-menu__check" aria-hidden="true">{item.checked && <Icon name="check" size={15} strokeWidth={2.4} />}</span>,
            }))}
          />
        )}
      </div>
    </div>
  )
}
