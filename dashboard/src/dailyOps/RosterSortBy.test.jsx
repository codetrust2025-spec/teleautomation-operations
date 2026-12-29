/**
 * Daily Ops: the Sort dropdown (owner, 20 Dec 2026).
 *
 * Two orders, Latest to oldest by default and Oldest to latest, each by the
 * interview's date and time together. Its own dropdown in the controls row
 * (it was the eleven-order Sort by inside Filters). It works on whatever
 * search, date, status and filters put on screen, in each section of the
 * page, survives a reload, and only changes the order: no request is made for
 * it, no record is touched, and Reset Filters leaves it. Names are invented.
 */
import React from 'react'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../context/AuthContext.jsx', () => ({
  useAuth: () => ({ role: 'admin', reference: '', enabled: false }),
}))
vi.mock('../context/ConfirmContext.jsx', () => ({
  useConfirm: () => ({ confirm: vi.fn(async () => true) }),
}))

import { DailyOpsPanel } from './DailyOpsPanel.jsx'
import {
  DEFAULT_ROSTER_SORT, ROSTER_SORT_OPTIONS, ROSTER_SORT_STORAGE_KEY, minutesOfDay, readRosterSort, saveRosterSort, sortRosterRows,
} from './rosterSort.js'

const row = (id, name, date, time, extra = {}) => ({
  id, name: `${name} Fakename`, phone: '9000000001', date, time, time_end: '', technology: 'Python',
  interview_round: 'L1', interview_attendee: 'Staff One', interview_attendance_status: '', ...extra,
})

describe('sortRosterRows', () => {
  // Served deliberately out of order; 24-hour and 12-hour times mixed.
  const SERVED = [
    row('b', 'Bala', '2026-10-14', '15:00'),
    row('a', 'Asha', '2026-10-12', '10:00'),
    row('d', 'Dev', '2026-10-14', '09:30'),
    row('c', 'Chitra', '2026-10-13', '3:00 PM'),
  ]
  const ids = (rows, order) => sortRosterRows(rows, order).map(r => r.id).join('')

  it('offers exactly two orders, Latest to oldest first and by default', () => {
    expect(ROSTER_SORT_OPTIONS).toEqual([
      { value: 'date_desc', label: 'Latest to oldest' },
      { value: 'date_asc', label: 'Oldest to latest' },
    ])
    expect(DEFAULT_ROSTER_SORT).toBe('date_desc')
  })

  it('runs Latest to oldest by default: date, then time, both newest first', () => {
    expect(ids(SERVED)).toBe('bdca')
    expect(ids(SERVED, 'date_desc')).toBe('bdca')
  })

  it('runs Oldest to latest when asked: date, then time, both earliest first', () => {
    expect(ids(SERVED, 'date_asc')).toBe('acdb')
  })

  it('orders one day by its times, 12-hour and 24-hour alike', () => {
    const day = [
      row('m', 'M', '2026-10-30', '11:00 AM'), row('e', 'E', '2026-10-30', '17:30'),
      row('n', 'N', '2026-10-30', '2:30 PM'), row('t', 'T', '2026-10-30', '3:30 PM'), row('f', 'F', '2026-10-30', '15:00'),
    ]
    expect(ids(day, 'date_desc')).toBe('etfnm')
    expect(ids(day, 'date_asc')).toBe('mnfte')
  })

  it('reads the year: a later year is later, whatever the month', () => {
    const rows = [
      row('oct', 'Oct', '2026-10-12', '11:00'), row('jun27', 'Jun', '2027-06-19', '14:00'),
      row('dec', 'Dec', '2026-12-10', '16:00'), row('sep25', 'Sep', '2025-09-16', '14:00'),
    ]
    expect(sortRosterRows(rows, 'date_desc').map(r => r.id)).toEqual(['jun27', 'dec', 'oct', 'sep25'])
    expect(sortRosterRows(rows, 'date_asc').map(r => r.id)).toEqual(['sep25', 'oct', 'dec', 'jun27'])
  })

  it('puts undated rows last, and on a day a slot with no readable time after the timed ones, either way', () => {
    const input = [row('x', 'X', '', '10:00'), row('t', 'T', '2026-10-12', 'soon'), row('a', 'A', '2026-10-12', '09:00'), row('l', 'L', '2026-10-13', '08:00')]
    expect(ids(input, 'date_desc')).toBe('latx')
    expect(ids(input, 'date_asc')).toBe('atlx')
    // The input is left as it was.
    expect(input.map(r => r.id).join('')).toBe('xtal')
  })

  it('falls back to the default for an order it does not know (an old saved choice)', () => {
    for (const old of ['time_asc', 'round', 'status', 'missing_company_first', 'by_name']) {
      expect(ids(SERVED, old)).toBe(ids(SERVED, 'date_desc'))
    }
  })

  it.each([
    ['15:00', 900], ['9:05', 545], ['3:00 PM', 900], ['12:15 am', 15], ['12:00 PM', 720], ['11:30am', 690],
    ['', null], ['25:00', null], ['soon', null],
  ])('reads %s as %s minutes', (value, minutes) => {
    expect(minutesOfDay(value)).toBe(minutes)
  })
})

describe('the saved choice', () => {
  beforeEach(() => window.localStorage.clear())

  it('defaults to Latest to oldest when nothing or something unknown is saved', () => {
    expect(readRosterSort()).toBe('date_desc')
    window.localStorage.setItem(ROSTER_SORT_STORAGE_KEY, 'time_asc')
    expect(readRosterSort()).toBe('date_desc')
  })

  it('does not carry a choice saved under the old default over to the new one', () => {
    expect(ROSTER_SORT_STORAGE_KEY).toBe('ta.dailyOps.rosterSort.v4')
    window.localStorage.setItem('ta.dailyOps.rosterSort.v3', 'date_asc')
    expect(readRosterSort()).toBe('date_desc')
  })

  it('keeps a valid choice and ignores an invalid one', () => {
    saveRosterSort('date_asc')
    expect(readRosterSort()).toBe('date_asc')
    saveRosterSort('by_name')
    expect(window.localStorage.getItem(ROSTER_SORT_STORAGE_KEY)).toBe('date_asc')
  })

  it('falls back to the default when storage is blocked', () => {
    const spy = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('blocked') })
    expect(readRosterSort()).toBe('date_desc')
    spy.mockRestore()
  })
})

describe('Sort on the Daily Ops page', () => {
  // Today in IST is 14 Oct 2026 (07:30 IST); every row is still to come.
  const TODAY = '2026-10-14'
  const UPCOMING = [
    row('b', 'Bala', TODAY, '15:00', { interview_round: 'L2', interview_attendee: 'Staff Two' }),
    row('a', 'Asha', '2026-10-16', '10:00'),
    row('d', 'Dev', TODAY, '09:30', { interview_round: 'L2', interview_attendance_status: 'attended', interview_feedback: 'excellent' }),
    row('c', 'Chitra', '2026-10-15', '3:00 PM', { interview_attendee: 'Staff Two' }),
    row('e', 'Esha', TODAY, '2:00 PM', { interview_round: 'L2', interview_attendee: 'Staff Two', interview_attendance_status: 'attended', interview_feedback: 'good' }),
    row('g', 'Gita', TODAY, '11:00', { interview_attendance_status: 'attended', interview_feedback: 'good' }),
  ]
  const LATEST_FIRST = ['Asha', 'Chitra', 'Bala', 'Esha', 'Gita', 'Dev']
  const OLDEST_FIRST = [...LATEST_FIRST].reverse()
  let ended
  let calls

  /** The server: the same filters the real endpoints apply, rows in no particular order. */
  const serve = (rows, url) => rows.filter(r => {
    const attendees = url.searchParams.getAll('attendee')
    const rounds = url.searchParams.getAll('round')
    const search = (url.searchParams.get('search') || '').toLowerCase()
    const day = url.searchParams.get('date')
    return (!attendees.length || attendees.includes(r.interview_attendee))
      && (!rounds.length || rounds.includes(r.interview_round))
      && (!search || r.name.toLowerCase().includes(search))
      && (!day || r.date === day)
  })

  beforeEach(() => {
    window.localStorage.clear()
    vi.useFakeTimers({ shouldAdvanceTime: true })
    vi.setSystemTime(new Date('2026-10-14T02:00:00Z'))
    ended = []
    calls = []
    vi.stubGlobal('fetch', vi.fn(async input => {
      const url = new URL(String(input), 'http://localhost')
      calls.push(url)
      const reply = body => ({ ok: true, status: 200, headers: { get: () => 'application/json' }, json: async () => body })
      if (url.pathname.endsWith('/interviews/global')) {
        return reply({
          status: 'ok', attendee_options: ['Staff One', 'Staff Two', 'Tool'], default_attendee: 'Staff One',
          interviews: { by_candidate: UPCOMING.map(r => ({ name: r.name, scheduled: 1 })) },
          available_months: [], booking_overview: { total: 0, by_candidate: [], by_level: [], by_technology: [] },
        })
      }
      if (url.pathname.endsWith('/interviews/monitor')) {
        const rows = serve(url.searchParams.get('pending_status') === 'true' ? ended : UPCOMING, url)
        return reply({ status: 'ok', interviews: rows, count: rows.length, awaiting_interviews: [] })
      }
      if (url.pathname.endsWith('/interviews/daily')) {
        const rows = serve([...ended, ...UPCOMING], url)
        return reply({ status: 'ok', interviews: rows, count: rows.length })
      }
      return reply({ status: 'ok' })
    }))
  })

  afterEach(() => {
    cleanup()
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  // The first name, read from the Candidate cell alone.
  const nameOf = tr => tr.querySelector('td[data-label="Candidate"]').textContent.match(/([A-Z][a-z]+) Fakename/)?.[1]
  const names = section => [...document.querySelectorAll(`.ops-roster-section--${section} tr.ops-interview-row`)].map(nameOf)
  const shown = () => [...document.querySelectorAll('tr.ops-interview-row')].map(nameOf)
  const sortBox = () => screen.getByRole('combobox', { name: 'Sort by' })
  const sortBy = value => fireEvent.change(sortBox(), { target: { value } })
  const rosterCalls = () => calls.filter(url => /\/interviews\/(daily|monitor)$/.test(url.pathname))
  const resetButton = () => screen.getByRole('button', { name: /^Reset Filters/ })

  async function renderPanel() {
    const view = render(<DailyOpsPanel />)
    await waitFor(() => expect(names('upcoming')).toHaveLength(UPCOMING.length))
    await act(async () => { await Promise.resolve() })
    return view
  }

  it('is a dropdown of its own after Pending Status, Latest to oldest by default, with two orders', async () => {
    await renderPanel()
    const box = sortBox()
    expect(box.value).toBe('date_desc')
    expect([...box.options].map(o => o.textContent)).toEqual(['Latest to oldest', 'Oldest to latest'])
    // Not inside the Filters panel, and Today still sits beside Filters.
    expect(box.closest('.ui-filter-panel, [role="dialog"]')).toBeNull()
    expect(screen.getByRole('button', { name: /^Pending Status/ }).nextElementSibling).toBe(box.closest('label'))
    expect(screen.getByRole('button', { name: /^Filters/ }).closest('.ops-filter-dropdown-wrap').nextElementSibling)
      .toBe(screen.getByRole('button', { name: 'Today' }))
    expect(names('upcoming')).toEqual(LATEST_FIRST)
  })

  it('reorders at once with no request, keeps the choice through a reload, and is no filter to Reset', async () => {
    const { unmount } = await renderPanel()
    const before = calls.length
    sortBy('date_asc')
    expect(names('upcoming')).toEqual(OLDEST_FIRST)
    expect(calls.length).toBe(before)
    expect(calls.every(url => !url.searchParams.has('sort'))).toBe(true)
    expect(window.localStorage.getItem(ROSTER_SORT_STORAGE_KEY)).toBe('date_asc')
    // A view preference: Filters counts nothing and Reset has nothing to put back.
    expect(screen.getByRole('button', { name: /^Filters/ })).toHaveAccessibleName('Filters')
    expect(resetButton()).toBeDisabled()

    unmount()
    await renderPanel()
    expect(sortBox().value).toBe('date_asc')
    expect(names('upcoming')).toEqual(OLDEST_FIRST)
    sortBy('date_desc')
    expect(names('upcoming')).toEqual(LATEST_FIRST)
  })

  it('keeps the chosen order through search, Filters, Profile + Round and Status, and Reset leaves it', async () => {
    await renderPanel()
    sortBy('date_asc')

    // Search (a new read from the server).
    fireEvent.change(screen.getByRole('textbox', { name: 'Candidate search' }), { target: { value: 'it' } })
    await waitFor(() => expect(rosterCalls().at(-1).searchParams.get('search')).toBe('it'))
    await waitFor(() => expect(names('upcoming')).toEqual(['Gita', 'Chitra']))
    sortBy('date_desc')
    expect(names('upcoming')).toEqual(['Chitra', 'Gita'])
    fireEvent.change(screen.getByRole('textbox', { name: 'Candidate search' }), { target: { value: '' } })
    await waitFor(() => expect(names('upcoming')).toEqual(LATEST_FIRST))

    // Filters: an attendee.
    sortBy('date_asc')
    fireEvent.click(screen.getByRole('button', { name: /^Filters/ }))
    fireEvent.click(within(screen.getByRole('group', { name: 'Attendee filter' })).getByRole('checkbox', { name: 'Staff Two' }))
    fireEvent.click(screen.getByRole('button', { name: /^Apply/ }))
    await waitFor(() => expect(rosterCalls().at(-1).searchParams.getAll('attendee')).toEqual(['Staff Two']))
    await waitFor(() => expect(names('upcoming')).toEqual(['Esha', 'Bala', 'Chitra']))
    sortBy('date_desc')
    expect(names('upcoming')).toEqual(['Chitra', 'Bala', 'Esha'])

    // Profile + Round: round L2 on top of the attendee.
    fireEvent.click(screen.getByRole('button', { name: /^Profile \+ Round/ }))
    fireEvent.click(within(screen.getByRole('group', { name: 'Interview rounds' })).getByRole('checkbox', { name: 'L2' }))
    await waitFor(() => expect(rosterCalls().at(-1).searchParams.getAll('round')).toEqual(['L2']))
    await waitFor(() => expect(names('upcoming')).toEqual(['Bala', 'Esha']))
    sortBy('date_asc')
    expect(names('upcoming')).toEqual(['Esha', 'Bala'])
    fireEvent.keyDown(document, { key: 'Escape' })

    // Reset puts every filter back and keeps Oldest to latest.
    fireEvent.click(resetButton())
    await waitFor(() => expect(names('upcoming')).toEqual(OLDEST_FIRST))
    expect(sortBox().value).toBe('date_asc')

    // Status: Attended, then its Good feedback (on the rows already loaded).
    fireEvent.click(screen.getByRole('button', { name: /^Status filter/ }))
    fireEvent.click(within(screen.getByRole('radiogroup', { name: 'Interview status' })).getByRole('radio', { name: /^Attended \(/ }))
    fireEvent.click(within(screen.getByRole('group', { name: 'Attended feedback' })).getByRole('checkbox', { name: /^Good \(/ }))
    expect(names('upcoming')).toEqual(['Gita', 'Esha'])
    sortBy('date_desc')
    expect(names('upcoming')).toEqual(['Esha', 'Gita'])
  })

  it('orders today and a status tab by time, both ways', async () => {
    await renderPanel()
    fireEvent.click(screen.getByRole('button', { name: 'Today' }))
    await waitFor(() => expect(rosterCalls().at(-1).searchParams.get('date')).toBe(TODAY))
    // 15:00, 2:00 PM, 11:00, 09:30.
    await waitFor(() => expect(shown()).toEqual(['Bala', 'Esha', 'Gita', 'Dev']))
    sortBy('date_asc')
    expect(shown()).toEqual(['Dev', 'Gita', 'Esha', 'Bala'])

    fireEvent.click(screen.getByRole('button', { name: /^Attended/ }))
    await waitFor(() => expect(shown()).toEqual(['Dev', 'Gita', 'Esha']))
    sortBy('date_desc')
    expect(shown()).toEqual(['Esha', 'Gita', 'Dev'])
  })

  it('orders a picked date the same way', async () => {
    await renderPanel()
    fireEvent.click(screen.getByRole('button', { name: /^Filter interviews by date/ }))
    fireEvent.click(within(screen.getByRole('dialog', { name: 'Choose a date' })).getByRole('button', { name: /Wednesday.*14.*October.*2026/ }))
    await waitFor(() => expect(rosterCalls().at(-1).searchParams.get('date')).toBe(TODAY))
    await waitFor(() => expect(shown()).toEqual(['Bala', 'Esha', 'Gita', 'Dev']))
    sortBy('date_asc')
    expect(shown()).toEqual(['Dev', 'Gita', 'Esha', 'Bala'])
  })

  it('sorts Pending Status and Upcoming each on its own', async () => {
    ended = [
      row('p1', 'Kiran', '2026-10-02', '10:00'),
      row('p2', 'Lata', '2026-10-13', '4:00 PM'),
      row('p3', 'Mohan', '2026-10-13', '09:00'),
    ]
    await renderPanel()
    await waitFor(() => expect(names('ended')).toHaveLength(3))
    expect(names('ended')).toEqual(['Lata', 'Mohan', 'Kiran'])
    expect(names('upcoming')).toEqual(LATEST_FIRST)
    sortBy('date_asc')
    expect(names('ended')).toEqual(['Kiran', 'Mohan', 'Lata'])
    expect(names('upcoming')).toEqual(OLDEST_FIRST)
    // The sections keep their place: Pending Status first.
    expect([...document.querySelectorAll('tbody.ops-roster-section')].map(s => s.className.match(/--(\w+)/)[1]))
      .toEqual(['ended', 'upcoming'])
  })
})

// jsdom lays nothing out, so the fit on the desktop row is read from the
// stylesheet; the widths it was measured at are in the comment beside it.
describe('Sort on the desktop controls row', () => {
  const CSS = readFileSync(join(dirname(fileURLToPath(import.meta.url)), '..', 'dailyOps.css'), 'utf-8').replace(/\r\n/g, '\n')
  /** Everything inside every `@media <query> {` block, nested braces kept. */
  const media = query => {
    const head = `@media ${query} {`
    const found = []
    for (let at = CSS.indexOf(head); at !== -1; at = CSS.indexOf(head, at + 1)) {
      let depth = 0
      let end = at + head.length - 1
      for (; end < CSS.length; end += 1) {
        if (CSS[end] === '{') depth += 1
        else if (CSS[end] === '}' && (depth -= 1) === 0) break
      }
      found.push(CSS.slice(at + head.length, end))
    }
    return found.join('\n')
  }

  it('keeps its whole width on one row that never wraps; the search box takes what is left', () => {
    const desktop = media('(min-width: 1101px)')
    // Squeezed, it read "Latest to old…" at 1440px and ran over Reset at 1101px.
    expect(desktop).toMatch(/\.ops-roster-controls \.ops-roster-sort \{ flex: none; \}/)
    // One row at every desktop width (owner, 20 Dec 2026): no second line.
    expect(desktop).toMatch(/\.ops-roster-controls \{ flex-wrap: nowrap; \}/)
    expect(desktop).not.toMatch(/flex-wrap: wrap/)
    // The search box gives way, down to its icon, so the row never runs out of its frame.
    expect(desktop).toMatch(/\.ops-roster-controls \.ops-roster-search \{ flex: 1 1 0; min-width: 36px; \}/)
  })

  it('drops its icon below 1600px with the other decorative ones', () => {
    const narrow = media('(min-width: 1101px) and (max-width: 1599px)')
    expect(narrow).toMatch(/\.ops-roster-controls \.ops-roster-sort \.ui-filter-select__icon \{ display: none; \}/)
    expect(narrow).toMatch(/\.ops-roster-controls \.ops-roster-sort select \{ padding-left: 11px; \}/)
    for (const icon of ['ops-datepicker__icon', 'ops-datepicker__caret', 'ops-levels-trigger__chevron', 'ui-filter-button__icon', 'ui-filter-button__chevron']) {
      expect(narrow, icon).toContain(`.ops-roster-controls .${icon}`)
    }
    // The old 1400px tier is gone: one tier for the icons.
    expect(CSS).not.toContain('@media (min-width: 1101px) and (max-width: 1399px)')
  })

  it('tightens the row below 1280px instead of wrapping it', () => {
    const compact = media('(min-width: 1101px) and (max-width: 1279px)')
    // The date control keeps its value and its screen-reader name, not the "Date" label.
    expect(compact).toMatch(/\.ops-roster-controls \.ops-datepicker__label \{ display: none; \}/)
    expect(compact).toMatch(/\.ops-roster-controls \.ui-filter-button \{ padding-left: 7px; padding-right: 7px; gap: 4px; \}/)
    expect(compact).toMatch(/\.ops-roster-controls \.ops-roster-sort select \{ min-width: 0; padding-right: 24px; \}/)
  })
})
