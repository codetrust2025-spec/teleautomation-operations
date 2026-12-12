/**
 * The opening view's counters count today (Phase 2, F4 and F11, 12 Dec 2026).
 *
 * The page opens on Pending Status and Upcoming: interviews with no status,
 * every one. Counted from those rows, the counters read Attended 0 and
 * Not attended 0 all day, while Bookings Analytics, for the same data, said
 * otherwise. On the opening view they now count today, from the summary
 * Bookings Analytics reads for that day, under the same filters, and say so
 * above them. A counter opens Today's list narrowed to what it counts; in
 * every other view the counters count the list below, as before.
 * Names are invented.
 */
import React from 'react'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../context/AuthContext.jsx', () => ({
  useAuth: () => ({ role: 'admin', reference: '', enabled: false }),
}))
vi.mock('../context/ConfirmContext.jsx', () => ({
  useConfirm: () => ({ confirm: vi.fn(async () => true) }),
}))

import { DailyOpsPanel, kpiScopeCaption } from './DailyOpsPanel.jsx'
import { RANGE_PRESETS, comparisonFor, presetRange } from '../bookingsAnalytics/analyticsData.js'

const TODAY = '2026-09-28'
let calls
let summaryFails
let todayCounts
let ended

function jsonResponse(body, status = 200) {
  return { ok: status < 400, status, headers: { get: () => 'application/json' }, json: async () => body }
}

const row = (id, name, extra = {}) => ({
  id, name, phone: '9000000001', date: TODAY, time: '10:00', time_end: '11:00', technology: 'Python',
  interview_round: 'L1', interview_attendee: 'Bhavana', interview_attendance_status: '', ...extra,
})
const ENDED = [row('e1', 'Vikram Testname', { date: '2026-09-25' })]
const UPCOMING = [row('u1', 'Asha Testname', { time: '15:00' }), row('u2', 'Bina Testname', { date: '2026-09-30' })]
const TODAYS = [
  row('t1', 'Asha Testname', { time: '15:00' }),
  row('t2', 'Chandra Testname', { time: '08:00', interview_attendance_status: 'attended' }),
  row('t3', 'Dev Testname', { time: '09:00', interview_attendance_status: 'attended' }),
  row('t4', 'Esha Testname', { time: '09:30', interview_attendance_status: 'not_attended' }),
]

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  vi.setSystemTime(new Date(`${TODAY}T06:00:00Z`))
  calls = []
  summaryFails = false
  todayCounts = { count: 4, pending_count: 1, attended_count: 2, not_attended_count: 1 }
  ended = ENDED
  vi.stubGlobal('fetch', vi.fn(async (input) => {
    const url = new URL(String(input), 'http://localhost')
    calls.push(url)
    if (url.pathname.endsWith('/interviews/global')) {
      if (summaryFails) return jsonResponse({ status: 'error' }, 500)
      const today = url.searchParams.get('from') === TODAY && url.searchParams.get('to') === TODAY
      return jsonResponse({
        status: 'ok', available_months: [], awaiting_status_count: ended.length,
        interviews: today ? todayCounts : { count: 9, pending_count: 9 },
        booking_overview: { total: 0, by_candidate: [], by_level: [], by_technology: [] },
      })
    }
    if (url.pathname.endsWith('/interviews/monitor')) {
      const rows = url.searchParams.get('pending_status') === 'true' ? ended : UPCOMING
      return jsonResponse({ status: 'ok', interviews: rows, count: rows.length })
    }
    if (url.pathname.endsWith('/interviews/daily')) {
      return jsonResponse({ status: 'ok', interviews: TODAYS, count: TODAYS.length })
    }
    return jsonResponse({ status: 'ok', interviews: [], count: 0 })
  }))
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

async function renderPanel() {
  render(<DailyOpsPanel />)
  await waitFor(() => expect(screen.getByText('Vikram Testname')).toBeInTheDocument())
  await act(async () => { await Promise.resolve() })
}

const kpi = name => screen.getByRole('button', { name: new RegExp(`^${name}(?! Status)`) })
const value = name => kpi(name).querySelector('.ops-dash-kpi__value').textContent
const caption = () => document.querySelector('.ops-topbar__scope').textContent
const todayButton = () => screen.getByRole('button', { name: /^Today$/ })
const todaySummaryReads = () => calls.filter(url => url.pathname.endsWith('/interviews/global')
  && url.searchParams.get('from') === TODAY && url.searchParams.get('to') === TODAY)

describe('the opening view', () => {
  it("counts today, from the day's summary, and says so", async () => {
    await renderPanel()
    await waitFor(() => expect(value('Attended')).toBe('2'))
    expect(value('Scheduled')).toBe('4')
    expect(value('Pending')).toBe('1')
    expect(value('Not attended')).toBe('1')
    expect(caption()).toBe('Today · Mon 28 Sept')
    expect(screen.getByRole('group', { name: 'Today · Mon 28 Sept' })).toContainElement(kpi('Attended'))
    // The list below is still every interview waiting, whatever its date.
    expect(screen.getByText('Bina Testname')).toBeInTheDocument()
    const read = todaySummaryReads().at(-1)
    expect(read.searchParams.get('upcoming_only')).toBeNull()
    expect(read.searchParams.get('pending_status')).toBeNull()
  })

  it('opens Today narrowed to the status a counter counts, and then counts that list', async () => {
    await renderPanel()
    await waitFor(() => expect(value('Attended')).toBe('2'))
    fireEvent.click(kpi('Attended'))
    await waitFor(() => expect(todayButton()).toHaveAttribute('aria-pressed', 'true'))
    await waitFor(() => expect(kpi('Attended')).toHaveAttribute('aria-pressed', 'true'))
    await waitFor(() => expect(screen.getByText('Chandra Testname')).toBeInTheDocument())
    expect(screen.queryByText('Esha Testname')).toBeNull()
    // Today's list and today's summary agree, as they did before.
    expect(value('Attended')).toBe('2')
    expect(value('Scheduled')).toBe('4')
    expect(caption()).toBe('Today · Mon 28 Sept')
  })

  it('reads today once when the page opens, not again when the first rows arrive', async () => {
    await renderPanel()
    await waitFor(() => expect(value('Attended')).toBe('2'))
    await act(async () => { await vi.advanceTimersByTimeAsync(200) })
    expect(todaySummaryReads()).toHaveLength(1)
  })

  it('does not read today again when a filter changes the rows: the filter reads it itself', async () => {
    await renderPanel()
    await waitFor(() => expect(value('Attended')).toBe('2'))
    fireEvent.change(screen.getByLabelText('Candidate search'), { target: { value: 'Asha' } })
    await act(async () => { await vi.advanceTimersByTimeAsync(600) })
    await waitFor(() => expect(calls.some(url => url.pathname.endsWith('/interviews/monitor')
      && url.searchParams.get('search') === 'Asha')).toBe(true))
    await act(async () => { await vi.advanceTimersByTimeAsync(200) })
    const searched = todaySummaryReads().filter(url => url.searchParams.get('search') === 'Asha')
    const plain = todaySummaryReads().filter(url => !url.searchParams.get('search'))
    expect(plain).toHaveLength(1)
    expect(searched).toHaveLength(1)
  })

  it('reads today again when the roster sees a change, such as a status recorded in another tab', async () => {
    await renderPanel()
    await waitFor(() => expect(value('Attended')).toBe('2'))
    const before = todaySummaryReads().length
    // Elsewhere: Vikram's interview is marked Not attended.
    ended = []
    todayCounts = { count: 4, pending_count: 1, attended_count: 2, not_attended_count: 2 }
    await act(async () => { window.dispatchEvent(new Event('teleautomation:slot-booking-updated')) })
    await waitFor(() => expect(screen.queryByText('Vikram Testname')).toBeNull())
    await waitFor(() => expect(value('Not attended')).toBe('2'))
    expect(todaySummaryReads().length).toBe(before + 1)
  })

  it('does not read today again when a refresh finds nothing new', async () => {
    await renderPanel()
    await waitFor(() => expect(value('Attended')).toBe('2'))
    const before = todaySummaryReads().length
    await act(async () => { window.dispatchEvent(new Event('teleautomation:slot-booking-updated')) })
    await act(async () => { await vi.advanceTimersByTimeAsync(200) })
    expect(todaySummaryReads().length).toBe(before)
  })

  it('falls back to counting the list when the summary cannot be read', async () => {
    summaryFails = true
    await renderPanel()
    await waitFor(() => expect(value('Scheduled')).toBe('3'))
    expect(value('Pending')).toBe('3')
    expect(caption()).toBe('Pending & upcoming · the list below')
  })
})

describe('every other view', () => {
  it('counts the list below, and names it', async () => {
    await renderPanel()
    fireEvent.click(screen.getByRole('button', { name: /^Pending Status/ }))
    await waitFor(() => expect(caption()).toBe('Pending Status · the list below'))
    await waitFor(() => expect(value('Scheduled')).toBe('1'))
    expect(value('Attended')).toBe('0')
  })

  it('names the scope of a date, a period and Today', () => {
    expect(kpiScopeCaption({ todayActive: true, today: TODAY })).toBe('Today · Mon 28 Sept')
    expect(kpiScopeCaption({ selectedDate: '2026-09-30', today: TODAY })).toBe('Wed 30 Sept · the list below')
    expect(kpiScopeCaption({ selectedPreset: 'this_week', today: TODAY })).toMatch(/· the list below$/)
  })
})

describe('Bookings Analytics reads the same day', () => {
  it('offers Today, compared with yesterday', () => {
    expect(RANGE_PRESETS.map(preset => preset.id)).toContain('today')
    expect(presetRange('today', TODAY)).toEqual({ from: TODAY, to: TODAY })
    expect(comparisonFor('today', { from: TODAY, to: TODAY })).toEqual({ range: { from: '2026-09-27', to: '2026-09-27' }, label: 'vs yesterday' })
  })
})
