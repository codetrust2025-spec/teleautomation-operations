/**
 * No Attendance column (owner, 20 Dec 2026): the status reads in Status.
 *
 * The roster had an Attendance column and, on attended rows, a large faded
 * "ATTENDED" watermark: the same fact twice beside the feedback. The column
 * and the watermark are gone; the Status cell says the attendance status once,
 * read-only (it is changed in Edit), then the feedback badge with its note, and
 * an interview waiting for its status keeps Attended / Not attended there.
 * Names are invented.
 */
import React from 'react'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../context/AuthContext.jsx', () => ({
  useAuth: () => ({ role: 'admin', reference: '', enabled: false }),
}))
vi.mock('../context/ConfirmContext.jsx', () => ({
  useConfirm: () => ({ confirm: vi.fn(async () => true) }),
}))

import { DailyOpsPanel } from './DailyOpsPanel.jsx'

const here = dirname(fileURLToPath(import.meta.url))
const css = ['../dailyOps.css', '../styles/mobile.css'].map(file => readFileSync(join(here, file), 'utf-8')).join('\n')

const TODAY = '2026-10-06'

const row = (id, name, status, extra = {}) => ({
  id, name, phone: '9000000000', date: TODAY, time: '10:00', time_end: '10:30',
  technology: 'Python', interview_round: 'L1', interview_attendee: 'Beluna',
  interview_attendance_status: status, interview_booking_source: 'candidate_booked', ...extra,
})

const ROWS = [
  row('p', 'Asha Rao', ''),
  row('a', 'Vikram Devi', 'attended', { interview_feedback: 'good', interview_attendance_remark: 'went well' }),
  row('n', 'Meera Iyer', 'not_attended'),
  row('r', 'Ravi Kumar', 're_service'),
  row('w', 'Kiran Rao', '', { slot_phase: 'awaiting_status' }),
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
      return jsonResponse({ status: 'ok', interviews: {}, available_months: [], booking_overview: { total: 0, by_candidate: [], by_level: [], by_technology: [] } })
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

const rowOf = name => screen.getByText(name).closest('tr')
const statusCell = name => rowOf(name).querySelector('td[data-label="Status"]')

describe('the interview table', () => {
  it('has no Attendance column: no heading, no <col>, no cell', async () => {
    await renderPanel()
    const heads = [...document.querySelectorAll('thead th')].map(th => th.textContent.trim())
    expect(heads).toEqual(['Date', 'Time', 'Candidate', 'Company', 'Designation', 'Round', 'Screenshot', 'Status'])
    expect(document.querySelector('col.ops-col--attendance')).toBeNull()
    expect(document.querySelector('td[data-label="Attendance"]')).toBeNull()
    expect(document.querySelector('.ops-interview-attendance-cell')).toBeNull()
    // Every row still has one cell per heading.
    for (const tr of document.querySelectorAll('tr.ops-interview-row')) {
      expect(tr.querySelectorAll(':scope > td')).toHaveLength(heads.length)
    }
  })

  it.each([
    ['Asha Rao', 'Pending'],
    ['Vikram Devi', 'Attended'],
    ['Meera Iyer', 'Not attended'],
    ['Ravi Kumar', 'Re-Service'],
  ])('shows %s\'s attendance status once, read-only, in Status', async (name, label) => {
    await renderPanel()
    const cell = statusCell(name)
    const status = cell.querySelectorAll('.ops-attendance-status')
    expect(status).toHaveLength(1)
    expect(status[0].textContent.trim()).toBe(label)
    expect(status[0].getAttribute('aria-label')).toBe(`Attendance: ${label}`)
    // Nothing in the cell changes the status itself: that is Edit's job.
    expect(cell.querySelector('select, input')).toBeNull()
    // Written once in the row: nowhere else repeats it.
    expect(rowOf(name).querySelectorAll('.ops-attendance-status')).toHaveLength(1)
  })

  it('keeps the feedback badge and its note beside the status', async () => {
    await renderPanel()
    const cell = statusCell('Vikram Devi')
    expect(cell.textContent).toBe('AttendedGood')
    const badge = within(cell).getByRole('button', { name: 'Status: Good. Show notes' })
    fireEvent.mouseEnter(badge)
    expect(screen.getByRole('tooltip').textContent).toBe('went well')
    // No feedback and no note: the status alone, no badge and no dash after it.
    const plain = statusCell('Meera Iyer')
    expect(plain.textContent).toBe('Not attended')
    expect(plain.querySelector('.ops-feedback-pill, .ops-status-empty')).toBeNull()
  })

  it('keeps Attended / Not attended for an interview waiting for its status, in Status', async () => {
    await renderPanel()
    const cell = statusCell('Kiran Rao')
    const quick = within(cell).getByRole('group', { name: 'Record attendance for Kiran Rao' })
    expect(within(quick).getByRole('button', { name: 'Mark Kiran Rao attended' })).toBeInTheDocument()
    fireEvent.click(within(quick).getByRole('button', { name: 'Mark Kiran Rao not attended' }))
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
  })

  it('still colours the row by its status', async () => {
    await renderPanel()
    expect(rowOf('Vikram Devi').className).toContain('ops-interview-row--done')
    expect(rowOf('Meera Iyer').className).toContain('ops-interview-row--missed')
  })
})

describe('the stylesheets', () => {
  it('draw no ATTENDED watermark on an attended row', () => {
    expect(css).not.toMatch(/content\s*:\s*["']ATTENDED["']/)
    // The attended row keeps its green edge and tint.
    expect(css).toMatch(/\.ops-dash-table--v3 tbody tr\.ops-interview-row--done\{border-left-color:#22c55ecc/)
  })

  it('keep each piece of Status in its place on the phone card', () => {
    const mobile = readFileSync(join(here, '../styles/mobile.css'), 'utf-8').replace(/\r\n/g, '\n')
    const card = '.daily-ops-page.daily-ops-page--dashboard .ops-dash-table-wrap.ta-table-responsive--cards'
    const rule = selector => new RegExp(`${selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')} \\{([^}]*)\\}`).exec(mobile)?.[1] || ''
    // The cell steps aside so each piece is a column of the card's fourth row
    // (24 Dec 2026): attendance, then feedback, whose column holds Attended /
    // Not attended while a status is awaited.
    expect(rule(`${card} .ops-interview-row > td[data-label="Status"]`)).toMatch(/display: contents/)
    expect(mobile).toContain(`${card} .ops-attendance-status { grid-area: attn; }`)
    expect(mobile).toContain(`${card} .ops-interview-status-cell > .ops-status-badge { grid-area: feed;`)
    expect(rule(`${card} .ops-quick-status`)).toMatch(/grid-area: feed/)
    expect(mobile).not.toContain('td[data-label="Attendance"]')
  })

  it('hide the Pending pill behind Attended / Not attended on a desktop, as the Attendance cell did', () => {
    expect(css).toMatch(/\.ops-interview-status-cell:has\(\.ops-quick-status\) \.ops-attendance-status \{ display: none; \}/)
    expect(css).not.toMatch(/\.ops-interview-attendance-cell:has\(\.ops-quick-status\)/)
  })
})
