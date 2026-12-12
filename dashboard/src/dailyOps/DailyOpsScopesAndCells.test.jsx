/**
 * Daily Ops desktop polish, second pass.
 *
 * - Each status counter names its scope: "5 Pending" counts interviews in the
 *   current view with no status. The "Candidate tasks" pill that once sat beside
 *   them was removed from Daily Ops (20 Oct); candidate tasks are on Candidates.
 * - Every Screenshot cell is the same centred box: a thumbnail, a file that
 *   will not load, or a dash when there is none.
 * - The Actions cell is a table cell again (it was display:flex, which took it
 *   out of the row), right after a narrower Notes column.
 */
import React from 'react'
import { readFileSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../context/AuthContext.jsx', () => ({
  useAuth: () => ({ role: 'admin', reference: '', enabled: false }),
}))
vi.mock('../context/ConfirmContext.jsx', () => ({
  useConfirm: () => ({ confirm: vi.fn(async () => true) }),
}))
const pending = { works: [], count: 12, candidateCount: 9, loading: false, error: '' }
vi.mock('./PendingWorksProvider.jsx', async (importOriginal) => ({
  ...(await importOriginal()),
  usePendingWorksContext: () => pending,
}))

import { DailyOpsPanel, kpiScope } from './DailyOpsPanel.jsx'
import { STATUS_TABS } from './interviewStatuses.js'

const here = dirname(fileURLToPath(import.meta.url))
const CSS = readFileSync(join(here, '..', 'dailyOps.css'), 'utf-8').replace(/\r\n/g, '\n')
const TODAY = '2026-10-06'

/** The body of the laptop/desktop block this pass added. */
const DESKTOP = (() => {
  const at = CSS.indexOf('@media (min-width: 768px) {\n  .ops-dash-table--v3 td.ops-dash-attend-cell')
  if (at < 0) return ''
  let depth = 0
  for (let i = CSS.indexOf('{', at); i < CSS.length; i += 1) {
    if (CSS[i] === '{') depth += 1
    if (CSS[i] === '}') { depth -= 1; if (depth === 0) return CSS.slice(at, i + 1) }
  }
  return ''
})()
const rule = selector => {
  const at = DESKTOP.indexOf(`${selector} {`)
  return at < 0 ? '' : DESKTOP.slice(at, DESKTOP.indexOf('}', at))
}

const ROWS = [
  { id: 'a', name: 'Asha Rao', phone: '9000000001', date: TODAY, time: '10:00', time_end: '10:30', technology: 'Python',
    interview_round: 'L1', interview_attendee: 'Bhavana', interview_attendance_status: '', interview_booking_source: 'candidate_booked',
    slot_screenshot_proof: { url: '/files/a.png' } },
  { id: 'b', name: 'Vikram Devi', phone: '9000000002', date: TODAY, time: '12:00', time_end: '12:30', technology: 'Java',
    interview_round: 'L2', interview_attendee: 'Bhavana', interview_attendance_status: 'attended', interview_booking_source: 'ai_auto_booked' },
]

function jsonResponse(body) {
  return { ok: true, status: 200, headers: { get: () => 'application/json' }, json: async () => body }
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  vi.setSystemTime(new Date(`${TODAY}T06:00:00Z`))
  vi.stubGlobal('fetch', vi.fn(async (input) => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname.endsWith('/interviews/global')) {
      return jsonResponse({ status: 'ok', interviews: { count: 2, pending_count: 1, attended_count: 1 }, available_months: [], booking_overview: { total: 2, by_candidate: [], by_level: [], by_technology: [] } })
    }
    if (/\/interviews\/(daily|monitor)$/.test(url.pathname)) {
      return jsonResponse({ status: 'ok', interviews: ROWS, count: ROWS.length, awaiting_interviews: [] })
    }
    return jsonResponse({ status: 'ok' })
  }))
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

async function renderPanel() {
  render(<DailyOpsPanel />)
  await waitFor(() => expect(screen.getByText('Asha Rao')).toBeInTheDocument())
  await act(async () => { await Promise.resolve() })
}

describe('Candidate tasks are not on Daily Ops (20 Oct)', () => {
  it('shows no Candidate tasks pill, count or button, even with tasks open', async () => {
    await renderPanel()                                   // the provider says 12 tasks across 9 candidates
    expect(screen.queryByRole('button', { name: /candidate tasks/i })).toBeNull()
    expect(screen.queryByText(/candidate tasks/i)).toBeNull()
    expect(document.querySelector('.pending-works-pill, .pending-works-strip')).toBeNull()
    expect(document.querySelector('.ops-topbar__right').textContent).not.toMatch(/12/)
    // What stays: the status counters, the bookings by technology, the roster.
    expect(screen.getByRole('button', { name: /^Scheduled/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Pending(?! Status)/ })).toBeInTheDocument()
    expect(screen.getByText('Asha Rao')).toBeInTheDocument()
  })

  it('carries no styles for it, on a phone or a desktop', () => {
    expect(CSS).not.toMatch(/pending-works/)
  })
})

describe('every status counter says what it counts', () => {

  it('gives every status counter its scope', async () => {
    await renderPanel()
    const pendingTab = STATUS_TABS.find(tab => tab.filterValue === 'pending')
    expect(kpiScope(pendingTab)).toBe('Interviews in the current view with no status recorded yet')
    // The opening view's counters count today (Phase 2, F4) and say so.
    expect(screen.getByRole('button', { name: /^Pending(?! Status)/ })).toHaveAttribute('title', kpiScope(pendingTab, 'today'))
    expect(screen.getByRole('button', { name: /^Scheduled/ })).toHaveAttribute('title', "Every interview booked for today. Click to open Today's interviews.")
    expect(screen.getByRole('button', { name: /^Attended/ })).toHaveAttribute('title', "Today's interviews marked Attended. Click to list them.")
    // Any other view counts its own list.
    fireEvent.click(screen.getByRole('button', { name: /^Pending Status/ }))
    await waitFor(() => expect(screen.getByRole('button', { name: /^Scheduled/ })).toHaveAttribute('title', 'Every interview in the current view'))
    expect(screen.getByRole('button', { name: /^Attended/ })).toHaveAttribute('title', 'Interviews in the current view marked Attended')
  })
})

describe('the Screenshot column', () => {
  it('shows a dash, still named, when there is no screenshot', async () => {
    await renderPanel()
    const empty = screen.getByText('Vikram Devi').closest('tr').querySelector('td[data-label="Screenshot"] .ops-slot-shot-empty')
    expect(empty.textContent).toBe('—')
    expect(empty).toHaveAttribute('aria-label', 'No booking screenshot')
  })

  it('draws every screenshot cell as one centred box of one size', () => {
    expect(DESKTOP, 'the desktop block is missing').not.toBe('')
    expect(rule('.ops-dash-table--v3 td.ops-slot-shot-cell')).toMatch(/text-align:\s*center/)
    // The thumbnail and the empty cell share one rule, so one frame size.
    const frame = rule('.ops-dash-table--v3 .ops-slot-shot-thumb,\n  .ops-dash-table--v3 .ops-slot-shot-empty')
    expect(frame).toMatch(/width:\s*60px/)
    expect(frame).toMatch(/height:\s*34px/)
  })
})

describe('Status and Actions', () => {
  it('keeps the Actions cell a table cell, so it stays part of its row', () => {
    const cell = rule('.ops-dash-table--v3 td.ops-dash-attend-cell')
    expect(cell).toMatch(/display:\s*table-cell/)
    expect(cell).toMatch(/vertical-align:\s*middle/)
    expect(cell).toMatch(/text-align:\s*left/)
  })

  it('keeps Status (was Notes) narrower than Candidate', () => {
    // No row menu to sit beside since 12 Oct; Notes took some of the width
    // Attendance gave up when its dropdown became a pill.
    const width = col => new RegExp(`col\\.ops-col--${col}\\{width:([^}]+)\\}`).exec(CSS)?.[1]
    expect(width('status')).toBe('11%')
    expect(Number.parseFloat(width('status'))).toBeLessThan(Number.parseFloat(width('candidate')))
  })

  it('applies none of this to phones, which lay rows out as cards', () => {
    expect(CSS).toContain('@media (min-width: 768px) {\n  .ops-dash-table--v3 td.ops-dash-attend-cell')
  })
})
