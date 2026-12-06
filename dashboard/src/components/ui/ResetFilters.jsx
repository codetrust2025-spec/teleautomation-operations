import React from 'react'
import { Icon } from './Icon.jsx'

/**
 * Reset Filters: the one reset control of every page that filters a list.
 *
 * A page lists its filters once, each with the value the page opens at:
 *
 *   const filters = useFilterReset([
 *     { value: search, initial: '', set: setSearch },
 *     { value: company, initial: '', set: setCompany },
 *     { value: page, initial: 0, set: setPage, pagination: true },
 *   ])
 *   <ResetFilters filters={filters} />
 *
 * The hook says whether any filter is away from its default (`active`, which
 * is what enables the button), how many are (`count`), and gives `reset`,
 * which puts each one back and returns the list to page one. Only what a page
 * lists is touched: its module or tab, view and sort preferences and alert
 * settings are not filters, so a reset leaves them as they are.
 *
 * Fields:
 *   value, initial, set   the filter's current value, its default, its setter
 *   pagination            reset with the filters but never enables the button
 *   isActive(value)       when "set" is not simply "differs from initial"
 *
 * Values compare by content: a blank or space-only search is no filter, and
 * two lists holding the same entries in any order are the same selection.
 */
export function sameFilterValue(a, b) {
  if (Object.is(a, b)) return true
  if (typeof a === 'string' && typeof b === 'string') return a.trim() === b.trim()
  const list = value => (value instanceof Set ? [...value] : value)
  const left = list(a)
  const right = list(b)
  if (Array.isArray(left) && Array.isArray(right)) {
    return left.length === right.length
      && left.every(item => right.some(other => sameFilterValue(item, other)))
      && right.every(item => left.some(other => sameFilterValue(item, other)))
  }
  if (left && right && typeof left === 'object' && typeof right === 'object') {
    const keys = Object.keys(left)
    return keys.length === Object.keys(right).length
      && keys.every(key => Object.prototype.hasOwnProperty.call(right, key) && sameFilterValue(left[key], right[key]))
  }
  return false
}

function isSet(field) {
  return field.isActive ? Boolean(field.isActive(field.value)) : !sameFilterValue(field.value, field.initial)
}

/** Whether a field needs setting back: a search of spaces is no filter, but a reset still empties it. */
function needsReset(field) {
  if (typeof field.value === 'string' && typeof field.initial === 'string') return field.value !== field.initial
  return !sameFilterValue(field.value, field.initial)
}

/** The filter state a page's fields describe: { active, count, reset }. */
export function useFilterReset(fields, { onReset } = {}) {
  const set = fields.filter(field => !field.pagination && isSet(field))
  const reset = () => {
    for (const field of fields) {
      if (needsReset(field)) field.set(field.initial)
    }
    onReset?.()
  }
  return { active: set.length > 0, count: set.length, reset }
}

/**
 * The button. Disabled while nothing is filtered. `showCount` adds a badge of
 * how many filters are set. A page may hide the label at its own breakpoints
 * (`.ui-reset-filters__label`); the button keeps its name for screen readers.
 */
export function ResetFilters({
  filters,
  showCount = false,
  label = 'Reset Filters',
  className = '',
  title,
  iconSize = 16,
  ...props
}) {
  const { active, count, reset } = filters
  const badge = showCount && count > 0 ? count : 0
  return (
    <button
      type="button"
      className={['ui-reset-filters', className].filter(Boolean).join(' ')}
      disabled={!active}
      onClick={reset}
      title={title ?? (active ? 'Reset every filter to its default' : 'No filters to reset')}
      aria-label={badge ? `${label} (${badge} set)` : label}
      {...props}
    >
      <Icon name="reset" size={iconSize} strokeWidth={2.1} />
      <span className="ui-reset-filters__label">{label}</span>
      {badge > 0 && <span className="ui-reset-filters__count" aria-hidden="true">{badge}</span>}
    </button>
  )
}
