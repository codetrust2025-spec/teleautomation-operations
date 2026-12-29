import React from 'react'
import { DateCalendarPicker } from '../../dailyOps/DateCalendarPicker.jsx'
import { resolveCalendarPreset } from '../../dailyOps/calendarDates.js'
import './commonActions.css'

/** The quick periods offered above both calendars; a pick sets both ends. */
export const RANGE_PRESETS = [
  { id: 'today', label: 'Today' },
  { id: 'thisWeek', label: 'This Week' },
  { id: 'thisMonth', label: 'This Month' },
  { id: 'thisYear', label: 'This Year' },
]

/**
 * A From and To date on the Daily Ops calendar, in place of a pair of native
 * date fields. Each end opens the same calendar, with the quick periods above
 * it; picking a period sets both ends. An end picked past the other moves the
 * other with it, so From never falls after To.
 *
 *   from, to   'YYYY-MM-DD' or ''
 *   onChange   ({ from, to })
 */
export function DateRangePicker({ from = '', to = '', onChange, presets = RANGE_PRESETS, label = 'Dates', className = '' }) {
  const setFrom = iso => onChange?.({ from: iso, to: to && to < iso ? iso : to })
  const setTo = iso => onChange?.({ from: from && from > iso ? iso : from, to: iso })
  const setPreset = id => {
    const range = resolveCalendarPreset(id)
    if (range) onChange?.({ from: range.from, to: range.to })
  }
  return (
    <div className={['ui-date-range', className].filter(Boolean).join(' ')} role="group" aria-label={label}>
      <DateCalendarPicker value={from} onSelectDate={setFrom} onSelectPreset={setPreset} presets={presets} upcoming={false} shortLabel="From" placeholder="Any" label={`${label}: from`} />
      <DateCalendarPicker value={to} onSelectDate={setTo} onSelectPreset={setPreset} presets={presets} upcoming={false} shortLabel="To" placeholder="Any" label={`${label}: to`} />
    </div>
  )
}

/** One date on the Daily Ops calendar, for a form. */
export function DateField({ value = '', onChange, label = 'Date', shortLabel = 'Date', placeholder = 'Pick a date' }) {
  return <DateCalendarPicker value={value} onSelectDate={onChange} presets={[]} upcoming={false} shortLabel={shortLabel} placeholder={placeholder} label={label} />
}

export default DateRangePicker
