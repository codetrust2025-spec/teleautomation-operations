/**
 * Sort for the Daily Ops interview roster: two orders (owner, 20 Dec 2026).
 *
 * Latest to oldest (the default) and Oldest to latest, both by each
 * interview's IST start -- its date and its time together, read from the
 * fields the roster rows already carry, never the label shown -- through the
 * helper the public Confirmed slots list sorts with too. A row with no date
 * goes last, and on its day a slot with no readable time goes after the ones
 * that have one. Nothing is requested for it and nothing is written except
 * the choice itself, kept in this browser so it survives a reload.
 */
import { compareInterviewStart, interviewClockMinutes } from '../utils/interviewChronology.js'

export const ROSTER_SORT_OPTIONS = [
  { value: 'date_desc', label: 'Latest to oldest' },
  { value: 'date_asc', label: 'Oldest to latest' },
]
export const DEFAULT_ROSTER_SORT = 'date_desc'
// v4 (20 Dec 2026): the default became Latest to oldest, so a choice saved
// under the old default does not hold the roster on Oldest to latest.
export const ROSTER_SORT_STORAGE_KEY = 'ta.dailyOps.rosterSort.v4'

const VALID = new Set(ROSTER_SORT_OPTIONS.map(option => option.value))

/** The saved choice, or the default when there is none, it is unknown, or storage is unavailable. */
export function readRosterSort() {
  try {
    const saved = window.localStorage.getItem(ROSTER_SORT_STORAGE_KEY)
    return VALID.has(saved) ? saved : DEFAULT_ROSTER_SORT
  } catch {
    return DEFAULT_ROSTER_SORT
  }
}

export function saveRosterSort(value) {
  if (!VALID.has(value)) return
  try {
    window.localStorage.setItem(ROSTER_SORT_STORAGE_KEY, value)
  } catch {
    // Private windows and blocked storage: the choice simply lasts until reload.
  }
}

/** "15:00", "9:05", "3:00 PM", "11:30am", "3 pm" -> minutes after midnight; null when unreadable. */
export const minutesOfDay = interviewClockMinutes

const COMPARE = {
  // The latest IST start first: date, then time, both newest first.
  date_desc: (a, b) => compareInterviewStart(a, b, -1),
  // The earliest IST start first: the order the server and Confirmed slots use.
  date_asc: (a, b) => compareInterviewStart(a, b, 1),
}

/** A new array in the chosen order; the input is left as it was. */
export function sortRosterRows(rows, order = DEFAULT_ROSTER_SORT) {
  const compare = COMPARE[order] || COMPARE[DEFAULT_ROSTER_SORT]
  return [...(rows || [])].sort(compare)
}
