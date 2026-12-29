/**
 * Pending Status and Upcoming, the page's opening view (8 Dec 2026; 11 Dec 2026).
 *
 * Before 8 Dec, a sitting whose end time passed with no outcome simply left
 * Upcoming and could only be found under an "All unresolved" filter the page
 * no longer offered, so interviews that had happened went missing. On 8 Dec
 * they became a second section under Upcoming. Earlier on 11 Dec they moved
 * behind one quick filter, Pending Status, and the page opened on it alone,
 * so seeing what was still to come took a second click. Later on 11 Dec the
 * owner asked for both at once: the page opens on Pending Status (ended, no
 * status, any date) and Upcoming straight under it, each with its own count
 * and a one-line message when empty, both in the Sort order (latest first by
 * default since 20 Dec 2026). The Pending Status button still narrows the
 * page to the ended ones. A row leaves only when its attendance or outcome is
 * recorded. Names are invented.
 */
import React from 'react'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../context/AuthContext.jsx', () => ({
  useAuth: () => ({ role: 'admin', reference: '', enabled: false }),
}))
vi.mock('../context/ConfirmContext.jsx', () => ({
  useConfirm: () => ({ confirm: vi.fn(async () => true) }),
}))

import { DailyOpsPanel } from './DailyOpsPanel.jsx'

const here = dirname(fileURLToPath(import.meta.url))
const roster = readFileSync(join(here, 'InterviewRoster.jsx'), 'utf-8')
const provider = readFileSync(join(here, 'PendingWorksProvider.jsx'), 'utf-8')

const NOW = '2026-09-28T06:00:00Z'
let calls

function jsonResponse(body) {
  return { ok: true, status: 200, headers: { get: () => 'application/json' }, json: async () => body }
}

function interviewRow(id, name, date, time, extra = {}) {
  return {
    id, name, phone: '9000000001', date, time, time_end: '11:00', technology: 'Python',
    interview_round: 'L1', interview_attendee: 'Beluna', interview_attendance_status: '', ...extra,
  }
}

const STILL_TO_COME = interviewRow('future', 'Asha Testname', '2026-09-30', '10:00')
const TIME_HAS_PASSED = interviewRow('overdue', 'Vikram Testname', '2026-09-02', '10:00', { slot_phase: 'awaiting_status' })
const NEXT_UP = interviewRow('soon', 'Bina Testname', '2026-09-28', '15:00')
const FURTHER_OFF = interviewRow('later', 'Chandra Testname', '2027-01-15', '09:00')

// What the server holds: rows ended with no status, and rows still to come.
let ended
let upcoming

function mockFetch() {
  calls = []
  vi.stubGlobal('fetch', vi.fn(async (input) => {
    const url = new URL(String(input), 'http://localhost')
    calls.push(url)
    if (url.pathname.endsWith('/interviews/global')) {
      // Today's summary (from = to = today) has its own counts.
      const today = url.searchParams.get('from') === url.searchParams.get('to')
      return jsonResponse({
        status: 'ok', interviews: today ? { count: 5, pending_count: 2, attended_count: 3 } : {}, available_months: [], awaiting_status_count: ended.length,
        booking_overview: { total: 0, by_candidate: [], by_level: [], by_technology: [] },
      })
    }
    if (url.pathname.endsWith('/interviews/monitor')) {
      if (url.searchParams.get('pending_status') === 'true') {
        return jsonResponse({ status: 'ok', interviews: ended, count: ended.length, awaiting_count: ended.length })
      }
      // An older server's second list must not leak into Upcoming.
      return jsonResponse({ status: 'ok', interviews: upcoming, count: upcoming.length,
                            awaiting_interviews: ended, awaiting_count: ended.length })
    }
    return jsonResponse({ status: 'ok', interviews: [], count: 0 })
  }))
}

async function renderPanel() {
  const view = render(<DailyOpsPanel />)
  await waitFor(() => expect(calls.length).toBeGreaterThan(0))
  await act(async () => { await Promise.resolve() })
  return view
}

const kpi = name => screen.getByRole('button', { name: new RegExp(`^${name}(?! Status)`) })
const section = key => document.querySelector(`tbody.ops-roster-section--${key}`)
const sectionTitle = key => section(key)?.querySelector('.ops-roster-section-title')?.textContent
const sectionCount = key => section(key)?.querySelector('.ops-roster-section-count')?.textContent
const sectionNames = key => [...section(key).querySelectorAll('tr.ops-interview-row')]
  .map(tr => tr.querySelector('.ops-interview-identity')?.textContent || tr.textContent)
  .map(text => [STILL_TO_COME, TIME_HAS_PASSED, NEXT_UP, FURTHER_OFF].find(row => text.includes(row.name))?.name)

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  vi.setSystemTime(new Date(NOW))
  ended = [TIME_HAS_PASSED]
  upcoming = [STILL_TO_COME]
  mockFetch()
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const pendingStatusButton = () => screen.getByRole('button', { name: /^Pending Status/ })

describe('as the page opens', () => {
  it('shows Pending Status, then Upcoming straight under it, with no click', async () => {
    await renderPanel()
    await waitFor(() => expect(sectionNames('upcoming')).toEqual(['Asha Testname']))
    expect(sectionNames('ended')).toEqual(['Vikram Testname'])
    expect(sectionTitle('ended')).toBe('Pending Status')
    expect(sectionTitle('upcoming')).toBe('Upcoming interviews')
    // Pending Status first, Upcoming second, in one table.
    const order = [...document.querySelectorAll('tbody.ops-roster-section')].map(node => node.className)
    expect(order).toEqual(['ops-roster-section ops-roster-section--ended', 'ops-roster-section ops-roster-section--upcoming'])
    expect(pendingStatusButton()).toHaveAttribute('aria-pressed', 'false')
    expect(pendingStatusButton()).toHaveTextContent('Pending Status (1)')
    // Both halves read at once, each the server's own rule.
    const monitor = calls.filter(url => url.pathname.endsWith('/interviews/monitor'))
    expect(monitor.map(url => url.searchParams.get('pending_status') === 'true' ? 'ended' : url.searchParams.get('upcoming_only') === 'true' ? 'upcoming' : '?').slice(0, 2))
      .toEqual(['ended', 'upcoming'])
  })

  it('counts each section on its own, and the counters count today, as Bookings Analytics does', async () => {
    ended = [TIME_HAS_PASSED]
    upcoming = [FURTHER_OFF, STILL_TO_COME, NEXT_UP]
    await renderPanel()
    await waitFor(() => expect(sectionCount('upcoming')).toBe('3'))
    expect(sectionCount('ended')).toBe('1')
    expect(pendingStatusButton()).toHaveTextContent('Pending Status (1)')
    // Counted from the rows shown, this list read Attended 0 all day: it only
    // holds interviews with no status. The counters count today instead
    // (Phase 2, F4), from the summary Bookings Analytics reads for that day,
    // under the same filters, and the caption says so.
    await waitFor(() => expect(kpi('Scheduled').textContent).toBe('Scheduled5'))
    expect(kpi('Pending').textContent).toBe('Pending2')
    expect(kpi('Attended').textContent).toBe('Attended3')
    const todayRead = calls.find(url => url.pathname.endsWith('/interviews/global') && url.searchParams.get('from') === url.searchParams.get('to'))
    expect(todayRead.searchParams.get('from')).toBe('2026-09-28')
    expect(todayRead.searchParams.get('upcoming_only')).toBeNull()
    expect(document.querySelector('.ops-topbar__scope').textContent).toMatch(/^Today · /)
  })

  it('lists Upcoming latest first by default, nearest first on Oldest to latest, whatever order the rows arrive in', async () => {
    upcoming = [STILL_TO_COME, NEXT_UP, FURTHER_OFF]
    await renderPanel()
    // 15 Jan 2027, 30 Sep, today 15:00.
    await waitFor(() => expect(sectionNames('upcoming')).toEqual(['Chandra Testname', 'Asha Testname', 'Bina Testname']))
    fireEvent.change(screen.getByRole('combobox', { name: 'Sort by' }), { target: { value: 'date_asc' } })
    expect(sectionNames('upcoming')).toEqual(['Bina Testname', 'Asha Testname', 'Chandra Testname'])
  })

  it('keeps Upcoming on screen when nothing is waiting for a status, with a one-line message', async () => {
    ended = []
    await renderPanel()
    await waitFor(() => expect(sectionNames('upcoming')).toEqual(['Asha Testname']))
    expect(sectionCount('ended')).toBe('0')
    const empty = section('ended').querySelector('.ops-roster-section-empty')
    expect(empty.textContent).toBe('All statuses are up to date.')
    // Compact: one row, no hint under the title, no page-wide empty block.
    expect(section('ended').querySelectorAll('tr')).toHaveLength(2)
    expect(section('ended').querySelector('.ops-roster-section-hint')).toBeNull()
    expect(document.querySelector('.ops-roster-empty')).toBeNull()
    expect(pendingStatusButton()).toHaveTextContent('Pending Status (0)')
  })

  it('keeps Pending Status on screen when nothing is coming up, with a one-line message', async () => {
    upcoming = []
    await renderPanel()
    await waitFor(() => expect(sectionNames('ended')).toEqual(['Vikram Testname']))
    expect(section('upcoming').querySelector('.ops-roster-section-empty').textContent).toBe('No upcoming interviews.')
    expect(sectionCount('upcoming')).toBe('0')
  })

  it('shows both titled sections even when both are empty', async () => {
    ended = []
    upcoming = []
    await renderPanel()
    await waitFor(() => expect(section('upcoming')).not.toBeNull())
    expect(section('ended').textContent).toContain('All statuses are up to date.')
    expect(section('upcoming').textContent).toContain('No upcoming interviews.')
    expect(document.querySelector('.ops-roster-empty')).toBeNull()
  })

  it('does not tell an operator everything is up to date when a filter is hiding the rows', async () => {
    await renderPanel()
    await waitFor(() => expect(sectionNames('ended')).toEqual(['Vikram Testname']))
    // A counter on the opening view opens Today's Attended (Phase 2, F4);
    // back on the opening view the Attended filter still holds.
    fireEvent.click(kpi('Attended'))
    await waitFor(() => expect(screen.getByRole('button', { name: /^Today$/ })).toHaveAttribute('aria-pressed', 'true'))
    fireEvent.click(screen.getByRole('button', { name: /^Today$/ }))
    await waitFor(() => expect(section('ended').querySelector('.ops-roster-section-empty')).not.toBeNull())
    expect(section('ended').textContent).not.toContain('All statuses are up to date.')
    // It names the filter (14 Dec 2026), and with nothing left anywhere it
    // says so first.
    expect(section('ended').querySelector('.ops-roster-section-empty').textContent).toBe('No interviews found. Nothing matches interview status Attended.')
    expect(section('upcoming').textContent).toContain('Nothing matches the same filters.')
  })
})

describe('Pending Status, a click away', () => {
  it('narrows the page to the ended ones, and a second click brings Upcoming back', async () => {
    await renderPanel()
    await waitFor(() => expect(sectionNames('upcoming')).toEqual(['Asha Testname']))
    fireEvent.click(pendingStatusButton())
    await waitFor(() => expect(section('upcoming')).toBeNull())
    expect(section('ended').textContent).toContain('Ended — awaiting status update')
    expect(screen.queryByText('Asha Testname')).toBeNull()
    expect(pendingStatusButton()).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(pendingStatusButton())
    await waitFor(() => expect(sectionNames('upcoming')).toEqual(['Asha Testname']))
    expect(sectionNames('ended')).toEqual(['Vikram Testname'])
  })
})

describe('the roster and the sidebar badge agree', () => {
  it('publishes upcoming + ended only from the unfiltered opening view', () => {
    expect(roster).toMatch(/const totalPending = countStatusRows\(visible, resolvedStatus\)\.pending_count/)
    expect(roster).toContain('const badgeCount = combinedView && !serverFiltered.current')
    expect(roster).toContain('publishPendingWorkChanged(badgeCount, { firstRead })')
  })

  it('leaves the sidebar badge reading interview_upcoming over every date', () => {
    expect(provider).toMatch(/usePendingInterviewsQuery\(\{\s*enabled: authReady,\s*deferMs: 8000,\s*days: 30,\s*\}\)/)
    expect(provider).toContain("all_time: 'true'")
  })
})
