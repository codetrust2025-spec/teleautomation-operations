/**
 * Daily Ops on a desktop: company, column widths, one Reset, quiet booking chips.
 *
 * - Every row says which company the interview is with, or that none was
 *   recorded, rather than leaving the reader to open the booking.
 * - The table is fixed-layout. Its headers carried no width, so all ten
 *   columns came out equal; a <colgroup> now gives each one its share, and it
 *   has to stay one <col> per <th> in the same order.
 * - No Actions column: a row click opens Edit (12 Oct), so Notes is the last column.
 * - Reset Filters puts back the period, date, search, candidate, attendee, level,
 *   profile and status tab together, and reloads the counters and the table
 *   even when nothing was set.
 * - The booking source is a small chip instead of a third line of
 *   "Candidate booked" in every row, still named on hover and to a reader.
 * - A screenshot whose file is gone shows an icon, not a broken image.
 */
import React from 'react'
import { readFileSync } from 'node:fs'
import { join, dirname } from 'node:path'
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
import { checkedFilterValues, closeMenus, tickProfileRound, tickedProfileRound, toggleFilterValue } from './filterMenuTestHelpers.js'

const here = dirname(fileURLToPath(import.meta.url))
const CSS = readFileSync(join(here, '..', 'dailyOps.css'), 'utf-8').replace(/\r\n/g, '\n')
const ROSTER = readFileSync(join(here, 'InterviewRoster.jsx'), 'utf-8').replace(/\r\n/g, '\n')

const TODAY = '2026-10-06'
let calls

function jsonResponse(body) {
  return { ok: true, status: 200, headers: { get: () => 'application/json' }, json: async () => body }
}

const ROWS = [
  {
    id: 'a', name: 'Asha Rao', phone: '9000000001', date: TODAY, time: '10:00', time_end: '10:30',
    technology: 'Python', interview_round: 'L1', interview_attendee: 'Staff Two', interview_attendance_status: '',
    interview_booking_source: 'ai_auto_booked', interview_company: 'Example Systems Pvt Ltd',
    interview_role: 'Senior Test Engineer', slot_screenshot_proof: { url: '/files/a.png' },
  },
  {
    id: 'b', name: 'Vikram Devi', phone: '9000000002', date: TODAY, time: '12:00', time_end: '12:30',
    technology: 'React JS', interview_round: 'L2', interview_attendee: 'Staff Two', interview_attendance_status: '',
    interview_booking_source: 'candidate_booked',
  },
  {
    id: 'c', name: 'Meera Iyer', phone: '9000000003', date: TODAY, time: '15:00', time_end: '15:30',
    technology: 'Java', interview_round: 'L1', interview_attendee: 'Tool', interview_attendance_status: '',
    interview_role: 'Java Developer',
  },
]

function mockFetch() {
  calls = []
  vi.stubGlobal('fetch', vi.fn(async (input) => {
    const url = new URL(String(input), 'http://localhost')
    calls.push(url)
    if (url.pathname.endsWith('/interviews/global')) {
      return jsonResponse({
        status: 'ok',
        // Who can attend comes from the server's people registry.
        attendee_options: ['Staff One', 'Staff Two', 'Tool'], default_attendee: 'Staff Two',
        interviews: {
          count: 3, pending_count: 3,
          by_candidate: ROWS.map(r => ({ name: r.name, scheduled: 1 })),
          by_technology: [{ name: 'Java' }, { name: 'Python' }, { name: 'React JS' }],
        },
        available_months: [{ value: '2026-10', label: 'Oct 2026', count: 3 }],
        booking_overview: { total: 3, by_candidate: [], by_level: [], by_technology: [] },
      })
    }
    if (/\/interviews\/(daily|monitor)$/.test(url.pathname)) {
      return jsonResponse({ status: 'ok', interviews: ROWS, count: ROWS.length, awaiting_interviews: [] })
    }
    return jsonResponse({ status: 'ok' })
  }))
}

const globalCalls = () => calls.filter(u => u.pathname.endsWith('/interviews/global'))
const rosterCalls = () => calls.filter(u => /\/interviews\/(daily|monitor)$/.test(u.pathname))

async function renderPanel() {
  const view = render(<DailyOpsPanel />)
  await waitFor(() => expect(screen.getByText('Asha Rao')).toBeInTheDocument())
  await act(async () => { await Promise.resolve() })
  return view
}

const rowOf = name => screen.getByText(name).closest('tr')
const cellOf = (name, label) => rowOf(name).querySelector(`td[data-label="${label}"]`)

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  vi.setSystemTime(new Date(`${TODAY}T06:00:00Z`))
  mockFetch()
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('company', () => {
  it('names the company and nothing else on the row', async () => {
    await renderPanel()
    const company = cellOf('Asha Rao', 'Company')
    expect(company.querySelector('.ops-interview-company__name').textContent).toBe('Example Systems Pvt Ltd')
    expect(company.textContent).toBe('Example Systems Pvt Ltd')
    expect(company.textContent).not.toContain('Senior Test Engineer')
  })

  it('says "Company not specified" when the evidence names no employer (8 Dec 2026), never guesses', async () => {
    await renderPanel()
    const none = cellOf('Vikram Devi', 'Company').querySelector('.ops-interview-company__none')
    expect(cellOf('Vikram Devi', 'Company').textContent).toBe('Company not specified')
    expect(none.getAttribute('aria-label')).toBe('Company not specified')
    expect(none.textContent).toBe('Company not specified')
    expect(none.getAttribute('title')).toMatch(/can be recorded in AI Mail Review/)
  })

  it('says "Company not specified" when just the role was recorded: a role is not a company', async () => {
    await renderPanel()
    const company = cellOf('Meera Iyer', 'Company')
    expect(company.textContent).toBe('Company not specified')
    expect(company.querySelector('.ops-interview-company__role')).toBeNull()
  })

  it('sits in its own column right after the candidate', async () => {
    await renderPanel()
    const heads = [...document.querySelectorAll('.ops-interview-table thead th')].map(th => th.textContent)
    expect(heads.slice(0, 4)).toEqual(['Date', 'Time', 'Candidate', 'Company'])
  })
})

describe('columns', () => {
  it('has no Actions column: Status is the last heading', async () => {
    await renderPanel()
    const heads = [...document.querySelectorAll('.ops-interview-table thead th')].map(th => th.textContent)
    expect(heads.at(-1)).toBe('Status')
    expect(heads).not.toContain('Notes')
    expect(heads).not.toContain('Actions')
  })

  it('gives every column a <col>, in the order of the headers', async () => {
    await renderPanel()
    const cols = [...document.querySelectorAll('.ops-interview-table colgroup col')].map(c => c.className.replace('ops-col ops-col--', ''))
    const heads = [...document.querySelectorAll('.ops-interview-table thead th')].map(th => th.textContent)
    // No Attendee column (owner, 29 Nov 2026), no Attendance column (owner, 20 Dec 2026).
    expect(cols).toEqual(['date', 'time', 'candidate', 'company', 'tech', 'round', 'screenshot', 'status'])
    expect(cols).toHaveLength(heads.length)
  })

  it('drops the attendee <col> with the attendee column', async () => {
    await renderPanel()
    fireEvent.click(screen.getByRole('button', { name: /^Filters/ }))
    toggleFilterValue('Attendee filter', 'Staff Two')
    fireEvent.click(screen.getByRole('button', { name: /^Apply/ }))
    await waitFor(() => expect(rosterCalls().at(-1).searchParams.get('attendee')).toBe('Staff Two'))
    await waitFor(() => expect(document.querySelectorAll('.ops-interview-table thead th')).toHaveLength(8))
    expect(document.querySelectorAll('.ops-interview-table colgroup col')).toHaveLength(8)
    expect(document.querySelector('col.ops-col--attendee')).toBeNull()
  })

  it('sizes them so the fixed-size cells fit, and Status has the Attendance column\'s share', () => {
    const width = col => new RegExp(`col\\.ops-col--${col}\\{width:([^}]+)\\}`).exec(CSS)?.[1]
    const pct = col => Number.parseFloat(width(col))
    // Status holds the attendance status and the feedback since 20 Dec 2026:
    // its 11% plus the 9% the Attendance column had, every other column as it was.
    expect(width('status')).toBe('20%')
    expect(width('attendance')).toBeUndefined()
    expect(pct('round')).toBeLessThan(pct('time'))
    // The thumbnail is 72px plus padding: a fixed size. There is no Actions column.
    expect(width('screenshot')).toBe('88px')
    expect(width('actions')).toBeUndefined()
    for (const col of ['date', 'time', 'candidate', 'company', 'tech', 'round', 'attendee', 'status']) {
      expect(width(col), `${col} has no width`).toMatch(/%$/)
    }
  })
})

describe('booking source', () => {
  it('is a chip that names itself, not a line of text', async () => {
    await renderPanel()
    const candidate = cellOf('Vikram Devi', 'Candidate')
    const chip = candidate.querySelector('.ops-booking-source--candidate')
    expect(chip.getAttribute('aria-label')).toBe('Candidate booked')
    expect(chip.getAttribute('title')).toMatch(/^Candidate booked:/)
    // No visible "Candidate booked" text in the row any more.
    expect(candidate.textContent).not.toContain('Candidate booked')
    expect(chip.querySelector('svg')).not.toBeNull()
  })

  it('keeps a visible AI mark on an automatic booking', async () => {
    await renderPanel()
    const chip = cellOf('Asha Rao', 'Candidate').querySelector('.ops-booking-source--auto')
    expect(chip.getAttribute('aria-label')).toBe('AI Auto-booked')
    expect(chip.textContent).toBe('AI')
  })

  it('shows nothing for a row whose source was never recorded', async () => {
    await renderPanel()
    expect(cellOf('Meera Iyer', 'Candidate').querySelector('.ops-booking-source')).toBeNull()
    expect(cellOf('Meera Iyer', 'Candidate').textContent).not.toContain('Booked')
  })
})

describe('icons', () => {
  it('draws the search and refresh marks as icons, and has no row menu at all', async () => {
    await renderPanel()
    expect(screen.queryByRole('button', { name: 'Actions for Asha Rao' })).toBeNull()
    expect(document.querySelector('svg.ta-icon--more-vertical')).toBeNull()
    expect(document.querySelector('.ops-roster-search .ui-filter-search__icon.ta-icon--search')).not.toBeNull()
    expect(screen.getByRole('button', { name: /Refresh/ }).querySelector('svg.ta-icon--refresh')).not.toBeNull()
    expect(ROSTER).not.toContain('>⋮<')
  })

  it('replaces a screenshot that will not load with an icon, still opening the viewer', async () => {
    await renderPanel()
    const shot = cellOf('Asha Rao', 'Screenshot')
    fireEvent.error(shot.querySelector('img'))
    await waitFor(() => expect(shot.querySelector('img')).toBeNull())
    const thumb = shot.querySelector('button.ops-slot-shot-thumb--missing')
    expect(thumb.querySelector('svg.ta-icon--image-off')).not.toBeNull()
    expect(thumb.getAttribute('title')).toMatch(/could not be loaded/)
  })
})

describe('Reset', () => {
  function openFilterPanel() {
    const trigger = screen.getByRole('button', { name: /^Filters/ })
    fireEvent.click(trigger)
  }

  it('is offered but disabled until a filter is set, and counts what it will put back', async () => {
    await renderPanel()
    const reset = screen.getByRole('button', { name: 'Reset Filters' })
    expect(reset).toBeDisabled()
    expect(reset).toHaveClass('ui-reset-filters')
    tickProfileRound('Interview rounds', 'L1')
    closeMenus()
    fireEvent.click(screen.getByRole('button', { name: /^Filter interviews by date/ }))
    const todayBtn = document.querySelector('.ops-datepicker__day--today')
    if (todayBtn) fireEvent.click(todayBtn)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Reset Filters (2 set)' })).toBeEnabled())
  })

  it('puts back date, search, candidate, attendee, level, profile and status in one click', async () => {
    await renderPanel()
    fireEvent.click(screen.getByRole('button', { name: /^Filter interviews by date/ }))
    const todayBtn = document.querySelector('.ops-datepicker__day--today')
    if (todayBtn) fireEvent.click(todayBtn)
    fireEvent.change(screen.getByLabelText('Candidate search'), { target: { value: 'asha' } })
    openFilterPanel()
    toggleFilterValue('Candidate filter', 'Asha Rao')
    toggleFilterValue('Attendee filter', 'Staff Two')
    fireEvent.click(screen.getByRole('button', { name: /^Apply/ }))
    tickProfileRound('Interview rounds', 'L1')
    tickProfileRound('Booking type', 'Round-wise')
    closeMenus()
    fireEvent.click(screen.getByRole('button', { name: /^Attended/ }))
    await waitFor(() => expect(globalCalls().at(-1).searchParams.get('channel')).toBe('profile'))

    fireEvent.click(screen.getByRole('button', { name: /^Reset Filters/ }))

    await waitFor(() => {
      const last = globalCalls().at(-1).searchParams
      for (const key of ['search', 'candidate', 'attendee', 'round', 'channel']) expect(last.get(key), key).toBeNull()
      expect(last.get('upcoming_only')).toBe('true')
    })
    await waitFor(() => {
      const last = rosterCalls().at(-1).searchParams
      for (const key of ['search', 'candidate', 'attendee', 'round', 'channel']) expect(last.get(key), key).toBeNull()
      expect(last.get('upcoming_only')).toBe('true')
    })
    // Reset goes back to the page's opening view, Pending Status and Upcoming (11 Dec 2026).
    expect(screen.getByRole('button', { name: /^Filter interviews by date/ })).toHaveTextContent('Upcoming')
    expect(screen.getByLabelText('Candidate search')).toHaveValue('')
    openFilterPanel()
    for (const field of ['Candidate filter', 'Attendee filter']) {
      expect(checkedFilterValues(field), field).toEqual([])
    }
    closeMenus()
    fireEvent.click(screen.getByRole('button', { name: 'Profile + Round' }))
    expect(tickedProfileRound('Booking type')).toEqual(['Profile-wise', 'Round-wise'])
    expect(tickedProfileRound('Interview rounds')).toEqual([])
    expect(screen.getByRole('button', { name: /^Scheduled/ })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: 'Reset Filters' })).toBeDisabled()
  })

  it('reloads the counters and the table when it resets; with nothing set it is off and Refresh reloads', async () => {
    await renderPanel()
    expect(screen.getByRole('button', { name: 'Reset Filters' })).toBeDisabled()
    // On the opening view a counter opens Today's list narrowed to its status
    // (Phase 2, F4): two things for Reset to put back.
    fireEvent.click(screen.getByRole('button', { name: /^Attended/ }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Reset Filters (2 set)' })).toBeEnabled())
    const before = { global: globalCalls().length, roster: rosterCalls().length }
    fireEvent.click(screen.getByRole('button', { name: /^Reset Filters/ }))
    await waitFor(() => expect(globalCalls().length).toBeGreaterThan(before.global))
    await waitFor(() => expect(rosterCalls().length).toBeGreaterThan(before.roster))
    expect(screen.getByRole('button', { name: 'Reset Filters' })).toBeDisabled()
  })
})
