/**
 * Daily Ops: no Designation filter (owner, 20 Dec 2026).
 *
 * Only the filter goes. The Designation column stays, with each interview's
 * designation in it, and the other filters -- Candidate and Attendee in
 * Filters, Profile + Round, Status -- are where they were. Nothing the page
 * asks the server for carries a designation. Names are invented.
 */
import React from 'react'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../context/AuthContext.jsx', () => ({
  useAuth: () => ({ role: 'admin', reference: '', enabled: false }),
}))
vi.mock('../context/ConfirmContext.jsx', () => ({
  useConfirm: () => ({ confirm: vi.fn(async () => true) }),
}))

import { DailyOpsPanel } from './DailyOpsPanel.jsx'

const ROWS = [
  { id: 'r1', name: 'Asha Fakename', phone: '9000000001', date: '2026-10-15', time: '10:00', technology: 'React JS',
    designation_id: 'react_js_developer', designation: 'React.js Developer', interview_round: 'L1', interview_attendance_status: '' },
  { id: 'r2', name: 'Bala Fakename', phone: '9000000002', date: '2026-10-16', time: '11:00', technology: 'Java',
    designation_id: 'java_developer', designation: 'Java Developer', interview_round: 'L2', interview_attendance_status: '' },
]

let calls

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  vi.setSystemTime(new Date('2026-10-14T02:00:00Z'))
  calls = []
  vi.stubGlobal('fetch', vi.fn(async input => {
    const url = new URL(String(input), 'http://localhost')
    calls.push(url)
    const reply = body => ({ ok: true, status: 200, headers: { get: () => 'application/json' }, json: async () => body })
    if (url.pathname.endsWith('/interviews/global')) {
      return reply({
        status: 'ok', attendee_options: ['Staff One', 'Tool'],
        // The summary still names the range's designations; the page offers no filter for them.
        interviews: { by_candidate: [], designation_options: [{ id: 'react_js_developer', label: 'React.js Developer', count: 1 }] },
        available_months: [], booking_overview: { total: 0, by_candidate: [], by_level: [], by_technology: [] },
      })
    }
    if (url.pathname.endsWith('/interviews/monitor')) {
      const rows = url.searchParams.get('pending_status') === 'true' ? [] : ROWS
      return reply({ status: 'ok', interviews: rows, count: rows.length, awaiting_interviews: [] })
    }
    if (url.pathname.endsWith('/designations/taxonomy')) {
      return reply({ status: 'ok', taxonomy: { designations: [{ id: 'react_js_developer', label: 'React.js Developer' }, { id: 'java_developer', label: 'Java Developer' }] } })
    }
    return reply({ status: 'ok' })
  }))
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

async function renderPanel() {
  render(<DailyOpsPanel />)
  await waitFor(() => expect(screen.getByText('Bala Fakename')).toBeInTheDocument())
  await act(async () => { await Promise.resolve() })
}

describe('Daily Ops filters', () => {
  it('offer no Designation filter, and Filters keeps Candidate and Attendee', async () => {
    await renderPanel()
    fireEvent.click(screen.getByRole('button', { name: /^Filters/ }))
    const panel = screen.getByRole('dialog', { name: 'Filter interviews' })
    expect(within(panel).queryByRole('group', { name: 'Designation filter' })).toBeNull()
    expect(within(panel).queryByText(/designation/i)).toBeNull()
    expect(within(panel).getByRole('group', { name: 'Candidate filter' })).toBeInTheDocument()
    expect(within(panel).getByRole('group', { name: 'Attendee filter' })).toBeInTheDocument()
    // Nor anywhere else among the controls.
    const controls = document.querySelector('.ops-roster-controls')
    expect(within(controls).queryByRole('button', { name: /designation/i })).toBeNull()
    expect(within(controls).queryByRole('combobox', { name: /designation/i })).toBeNull()
  })

  it('keep the Designation column and its data', async () => {
    await renderPanel()
    expect([...document.querySelectorAll('thead th')].map(th => th.textContent)).toContain('Designation')
    const designation = name => screen.getByText(name).closest('tr').querySelector('td[data-label="Designation"]').textContent
    expect(designation('Asha Fakename')).toBe('React.js Developer')
    expect(designation('Bala Fakename')).toBe('Java Developer')
  })

  it('send no designation with any read', async () => {
    await renderPanel()
    fireEvent.click(screen.getByRole('button', { name: /^Filters/ }))
    fireEvent.click(within(screen.getByRole('group', { name: 'Attendee filter' })).getByRole('checkbox', { name: 'Staff One' }))
    fireEvent.click(screen.getByRole('button', { name: /^Apply/ }))
    await waitFor(() => expect(calls.some(url => url.searchParams.get('attendee') === 'Staff One')).toBe(true))
    expect(calls.filter(url => url.searchParams.has('designation'))).toEqual([])
  })
})
