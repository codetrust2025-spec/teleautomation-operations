/**
 * Upcoming is two sections (8 Dec 2026): "Upcoming interviews" and
 * "Ended — awaiting status update".
 *
 * Before, a sitting whose end time passed with no outcome simply left
 * Upcoming and could only be found under a separate "All unresolved" filter,
 * so interviews that had happened went missing from the page operators work
 * from. Now it moves to the ended section, at any age, and leaves it only when
 * its attendance or outcome is recorded.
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

function interviewRow(id, name, date, time) {
  return {
    id, name, phone: '9000000001', date, time, time_end: '11:00', technology: 'Python',
    interview_round: 'L1', interview_attendee: 'Bhavana', interview_attendance_status: '',
  }
}

const STILL_TO_COME = interviewRow('future', 'Asha Rao', '2026-09-30', '10:00')
const TIME_HAS_PASSED = interviewRow('overdue', 'Vikram Devi', '2026-09-02', '10:00')

/** A server that still splits its rows, which the screen must not act on. */
function mockFetch() {
  calls = []
  vi.stubGlobal('fetch', vi.fn(async (input) => {
    const url = new URL(String(input), 'http://localhost')
    calls.push(url)
    if (url.pathname.endsWith('/interviews/global')) {
      return jsonResponse({
        status: 'ok', interviews: {}, available_months: [],
        booking_overview: { total: 0, by_candidate: [], by_level: [], by_technology: [] },
      })
    }
    if (url.pathname.endsWith('/interviews/monitor')) {
      if (url.searchParams.get('unresolved_only') === 'true') {
        return jsonResponse({ status: 'ok', interviews: [TIME_HAS_PASSED, STILL_TO_COME], count: 2,
                              awaiting_interviews: [] })
      }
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

describe('Upcoming', () => {
  it('shows what is still to come and what has ended without a status, in separate sections', async () => {
    await renderPanel()

    expect(await screen.findByText('Asha Rao')).toBeInTheDocument()
    expect(await screen.findByText('Vikram Devi')).toBeInTheDocument()
    const upcoming = document.querySelector('.ops-roster-section--upcoming')
    const ended = document.querySelector('.ops-roster-section--ended')
    expect(upcoming).not.toBeNull()
    expect(ended).not.toBeNull()
    expect(upcoming.textContent).toContain('Upcoming interviews')
    expect(upcoming.textContent).toContain('Asha Rao')
    expect(upcoming.textContent).not.toContain('Vikram Devi')
    expect(ended.textContent).toContain('Ended — awaiting status update')
    expect(ended.textContent).toContain('Vikram Devi')
    expect(ended.textContent).not.toContain('Asha Rao')
  })

  it('counts both sections in Pending, the number the sidebar badge counts', async () => {
    await renderPanel()
    await waitFor(() => expect(screen.getByText('Vikram Devi')).toBeInTheDocument())

    expect(screen.getByRole('button', { name: /^Pending/ }).textContent).toBe('Pending2')
  })

  it('asks for the ended rows in the Upcoming request', async () => {
    await renderPanel()
    await waitFor(() => expect(screen.getByText('Vikram Devi')).toBeInTheDocument())
    const roster = calls.find(url => url.pathname.endsWith('/interviews/monitor'))
    expect(roster.searchParams.get('upcoming_only')).toBe('true')
  })
})

describe('the roster and the sidebar badge agree', () => {
  it('publishes its pending total only from the unfiltered Upcoming view', () => {
    expect(roster).toMatch(/const totalPending = countStatusRows\(visible, resolvedStatus\)\.pending_count/)
    expect(roster).toContain('if (upcomingOnly && !unresolvedOnly && !narrowedRef.current) publishPendingWorkChanged(totalPending)')
  })

  it('leaves the sidebar badge reading the same 30-day horizon as Upcoming', () => {
    expect(provider).toMatch(/usePendingInterviewsQuery\(\{\s*enabled: authReady,\s*deferMs: 8000,\s*days: 30,\s*\}\)/)
  })
})
