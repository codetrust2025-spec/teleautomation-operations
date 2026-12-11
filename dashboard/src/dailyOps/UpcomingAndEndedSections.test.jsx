/**
 * Upcoming and "Ended — awaiting status update" (8 Dec 2026; 11 Dec 2026).
 *
 * Before 8 Dec, a sitting whose end time passed with no outcome simply left
 * Upcoming and could only be found under an "All unresolved" filter the page
 * no longer offered, so interviews that had happened went missing. On 8 Dec
 * they became a second section under Upcoming. On 11 Dec the owner asked for
 * them behind one quick filter instead: the page opens on Upcoming alone, and
 * Pending Status (N), beside Today, shows every ended one at any age, each
 * section titled. A row leaves only when its attendance or outcome is recorded.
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
    interview_round: 'L1', interview_attendee: 'Bhavana', interview_attendance_status: '', ...extra,
  }
}

const STILL_TO_COME = interviewRow('future', 'Asha Rao', '2026-09-30', '10:00')
const TIME_HAS_PASSED = interviewRow('overdue', 'Vikram Devi', '2026-09-02', '10:00', { slot_phase: 'awaiting_status' })

function mockFetch() {
  calls = []
  vi.stubGlobal('fetch', vi.fn(async (input) => {
    const url = new URL(String(input), 'http://localhost')
    calls.push(url)
    if (url.pathname.endsWith('/interviews/global')) {
      return jsonResponse({
        status: 'ok', interviews: {}, available_months: [], awaiting_status_count: 1,
        booking_overview: { total: 0, by_candidate: [], by_level: [], by_technology: [] },
      })
    }
    if (url.pathname.endsWith('/interviews/monitor')) {
      if (url.searchParams.get('pending_status') === 'true') {
        return jsonResponse({ status: 'ok', interviews: [TIME_HAS_PASSED], count: 1, awaiting_count: 1 })
      }
      // An older server's second list must not leak into Upcoming.
      return jsonResponse({ status: 'ok', interviews: [STILL_TO_COME], count: 1,
                            awaiting_interviews: [TIME_HAS_PASSED], awaiting_count: 1 })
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

const kpiPending = () => screen.getByRole('button', { name: /^Pending(?! Status)/ })

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  vi.setSystemTime(new Date(NOW))
  mockFetch()
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

// The page opens on Pending Status (11 Dec 2026); a click on it shows Upcoming.
const pendingStatusButton = () => screen.getByRole('button', { name: /^Pending Status/ })

describe('Pending Status, as the page opens', () => {
  it('shows the ended ones under "Ended — awaiting status update", and no Upcoming', async () => {
    await renderPanel()
    expect(await screen.findByText('Vikram Devi')).toBeInTheDocument()
    const ended = document.querySelector('.ops-roster-section--ended')
    expect(ended.textContent).toContain('Ended — awaiting status update')
    expect(ended.textContent).toContain('Vikram Devi')
    expect(screen.queryByText('Asha Rao')).toBeNull()
    expect(document.querySelector('.ops-roster-section--upcoming')).toBeNull()
    expect(kpiPending().textContent).toBe('Pending1')
    expect(pendingStatusButton()).toHaveAttribute('aria-pressed', 'true')
    expect(pendingStatusButton()).toHaveTextContent('Pending Status (1)')
    expect(calls.find(url => url.pathname.endsWith('/interviews/monitor')).searchParams.get('pending_status')).toBe('true')
  })
})

describe('Upcoming, a click on Pending Status away', () => {
  it('shows only what is still to come, under its own title', async () => {
    await renderPanel()
    await screen.findByText('Vikram Devi')
    fireEvent.click(pendingStatusButton())
    expect(await screen.findByText('Asha Rao')).toBeInTheDocument()
    expect(screen.queryByText('Vikram Devi')).toBeNull()
    const upcoming = document.querySelector('.ops-roster-section--upcoming')
    expect(upcoming.textContent).toContain('Upcoming interviews')
    expect(document.querySelector('.ops-roster-section--ended')).toBeNull()
    expect(kpiPending().textContent).toBe('Pending1')
  })

  it('still says how many ended interviews are waiting, on the Pending Status button', async () => {
    await renderPanel()
    await screen.findByText('Vikram Devi')
    fireEvent.click(pendingStatusButton())
    await screen.findByText('Asha Rao')
    expect(pendingStatusButton()).toHaveAttribute('aria-pressed', 'false')
    expect(pendingStatusButton()).toHaveTextContent('Pending Status (1)')
    const request = calls.filter(url => url.pathname.endsWith('/interviews/monitor')).at(-1)
    expect(request.searchParams.get('upcoming_only')).toBe('true')
  })
})

describe('the roster and the sidebar badge agree', () => {
  it('publishes upcoming + ended only from the unfiltered Upcoming view', () => {
    expect(roster).toMatch(/const totalPending = countStatusRows\(visible, resolvedStatus\)\.pending_count/)
    expect(roster).toContain('const badgeCount = upcomingOnly && !serverFiltered.current && lastAwaitingCount.current !== null')
    expect(roster).toContain('? totalPending + lastAwaitingCount.current')
    expect(roster).toContain('publishPendingWorkChanged(badgeCount)')
  })

  it('leaves the sidebar badge reading interview_upcoming over every date', () => {
    expect(provider).toMatch(/usePendingInterviewsQuery\(\{\s*enabled: authReady,\s*deferMs: 8000,\s*days: 30,\s*\}\)/)
    expect(provider).toContain("all_time: 'true'")
  })
})
