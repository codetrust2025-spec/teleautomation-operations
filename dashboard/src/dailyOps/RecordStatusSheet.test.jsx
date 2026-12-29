/**
 * Record status (Phase 2, F5, 12 Dec 2026): Attended / Not attended straight
 * from an interview waiting for its status.
 *
 * Recording an outcome took about eight interactions through the whole Edit
 * dialog. The two buttons open a short sheet that asks for exactly what the
 * dialog asks for when the outcome changes -- who attended, how it went
 * (Attended), a note -- and stops on the same checks: the round, the resume,
 * and the monitored Gmail an L2 / HR / Final Profile-wise Attended needs.
 * These tests drive the Daily Ops page itself and read the requests it sends.
 * Names are invented.
 */
import React from 'react'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

let role = 'admin'
vi.mock('../context/AuthContext.jsx', () => ({
  useAuth: () => ({ role, reference: '', enabled: true }),
}))
vi.mock('../context/ConfirmContext.jsx', () => ({
  useConfirm: () => ({ confirm: vi.fn(async () => true) }),
}))

import { DailyOpsPanel } from './DailyOpsPanel.jsx'
import { resetInterviewAttendees } from './interviewAttendees.js'

const NOW = '2026-09-28T06:00:00Z'
let calls
let ended
let upcoming
let gmailActive

function jsonResponse(body, status = 200) {
  return { ok: status < 400, status, headers: { get: () => 'application/json' }, json: async () => body }
}

function interviewRow(id, name, extra = {}) {
  return {
    id, name, phone: '9000000001', date: '2026-09-25', time: '10:00', time_end: '11:00', technology: 'Python',
    company_name: 'Sample Corp', interview_round: 'L1', interview_attendee: 'Staff One', interview_attendance_status: '',
    service_type: 'round_wise', ...extra,
  }
}

function mockFetch() {
  calls = []
  vi.stubGlobal('fetch', vi.fn(async (input, init = {}) => {
    const url = new URL(String(input), 'http://localhost')
    const body = init.body ? JSON.parse(init.body) : null
    calls.push({ url, method: init.method || 'GET', body })
    if (url.pathname.endsWith('/interviews/global')) {
      return jsonResponse({ status: 'ok', interviews: {}, available_months: [], awaiting_status_count: ended.length,
        booking_overview: { total: 0, by_candidate: [], by_level: [], by_technology: [] },
        // Who can attend comes from the server's people registry, not the dashboard.
        attendee_options: ['Staff One', 'Staff Two', 'Tool'], default_attendee: 'Staff Two' })
    }
    if (url.pathname.endsWith('/interviews/monitor')) {
      if (url.searchParams.get('pending_status') === 'true') {
        return jsonResponse({ status: 'ok', interviews: ended, count: ended.length, awaiting_count: ended.length })
      }
      return jsonResponse({ status: 'ok', interviews: upcoming, count: upcoming.length })
    }
    if (url.pathname.endsWith('/attended-gmail')) {
      return jsonResponse({ status: 'ok', active: gmailActive, monitored: [] })
    }
    if (url.pathname.endsWith('/interview-attendance')) {
      const id = url.pathname.split('/').at(-2)
      ended = ended.filter(row => row.id !== id)
      return jsonResponse({ status: 'ok' })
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

const row = name => screen.getByText(name).closest('tr')
const quick = (name, label) => within(row(name)).getByRole('button', { name: `Mark ${name} ${label}` })
const sheet = () => screen.getByRole('dialog', { name: 'Record status' })
const radio = (group, name) => within(within(sheet()).getByRole('radiogroup', { name: group })).getByRole('radio', { name })
const save = () => within(sheet()).getByRole('button', { name: /^Save status|^Saving/ })
const posted = () => calls.filter(call => call.method === 'POST' && call.url.pathname.endsWith('/interview-attendance'))
const patched = () => calls.filter(call => call.method === 'PATCH')

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  vi.setSystemTime(new Date(NOW))
  role = 'admin'
  gmailActive = true
  ended = [
    interviewRow('asha', 'Asha Testname'),
    interviewRow('ravi', 'Ravi Testname', { interview_round: '' }),
    interviewRow('meera', 'Meera Testname', { resume_missing: true }),
    interviewRow('kiran', 'Kiran Testname', { interview_round: 'L2', service_type: 'profile_service' }),
  ]
  upcoming = [interviewRow('bina', 'Bina Testname', { date: '2026-09-30' })]
  mockFetch()
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  resetInterviewAttendees()
})

describe('Attended / Not attended on the row', () => {
  it('sits on each interview waiting for its status, and only there', async () => {
    await renderPanel()
    await waitFor(() => expect(screen.getByText('Asha Testname')).toBeInTheDocument())
    expect(quick('Asha Testname', 'attended')).toBeInTheDocument()
    expect(quick('Asha Testname', 'not attended')).toBeInTheDocument()
    // Still to come: nothing to record yet.
    expect(within(row('Bina Testname')).queryByRole('button', { name: /^Mark / })).toBeNull()
  })

  it('opens Record status, not the Edit dialog', async () => {
    await renderPanel()
    await waitFor(() => expect(screen.getByText('Asha Testname')).toBeInTheDocument())
    fireEvent.click(quick('Asha Testname', 'attended'))
    expect(sheet()).toBeInTheDocument()
    expect(document.querySelector('form.ops-slot-modal')).toBeNull()
  })

  it('is not offered to someone who cannot change statuses', async () => {
    role = 'viewer'
    await renderPanel()
    await waitFor(() => expect(screen.getByText('Asha Testname')).toBeInTheDocument())
    expect(within(row('Asha Testname')).queryByRole('button', { name: /^Mark / })).toBeNull()
  })
})

describe('recording Attended', () => {
  it('asks for feedback and a note, then sends the request the Edit dialog sends', async () => {
    await renderPanel()
    await waitFor(() => expect(screen.getByText('Asha Testname')).toBeInTheDocument())
    fireEvent.click(quick('Asha Testname', 'attended'))

    expect(radio('Status', /Attended/)).toHaveAttribute('aria-checked', 'true')
    // The booked attendee is filled in, as in the Edit dialog.
    expect(radio('Attendee (who attended the interview?)', 'Staff One')).toHaveAttribute('aria-checked', 'true')
    expect(save()).toBeDisabled()
    fireEvent.click(radio('Interview feedback', 'Good'))
    expect(save()).toBeDisabled()
    fireEvent.change(within(sheet()).getByLabelText('Note'), { target: { value: 'Went well.' } })
    expect(save()).toBeEnabled()

    await act(async () => { fireEvent.click(save()) })
    await waitFor(() => expect(posted()).toHaveLength(1))
    expect(posted()[0].url.pathname).toBe('/candidates/asha/interview-attendance')
    expect(posted()[0].body).toEqual({ status: 'attended', remark: 'Went well.', attendee: 'Staff One', feedback: 'good' })
    // The slot itself is not touched.
    expect(patched()).toHaveLength(0)
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Record status' })).toBeNull())
    await waitFor(() => expect(screen.queryByText('Asha Testname')).toBeNull())
  })

  it('sends Not attended with the attendee and no feedback', async () => {
    await renderPanel()
    await waitFor(() => expect(screen.getByText('Asha Testname')).toBeInTheDocument())
    fireEvent.click(quick('Asha Testname', 'not attended'))
    expect(within(sheet()).queryByRole('radiogroup', { name: 'Interview feedback' })).toBeNull()
    fireEvent.click(radio('Attendee (who attended the interview?)', 'Staff Two'))
    fireEvent.change(within(sheet()).getByLabelText('Note'), { target: { value: 'No show.' } })
    await act(async () => { fireEvent.click(save()) })
    await waitFor(() => expect(posted()).toHaveLength(1))
    expect(posted()[0].body).toEqual({ status: 'not_attended', remark: 'No show.', attendee: 'Staff Two', feedback: '' })
  })

  it('offers the attendees the server names, and its default when none is booked', async () => {
    ended = [interviewRow('asha', 'Asha Testname', { interview_attendee: '' })]
    await renderPanel()
    await waitFor(() => expect(screen.getByText('Asha Testname')).toBeInTheDocument())
    fireEvent.click(quick('Asha Testname', 'not attended'))
    const group = within(sheet()).getByRole('radiogroup', { name: 'Attendee (who attended the interview?)' })
    expect(within(group).getAllByRole('radio').map(chip => chip.textContent)).toEqual(['Staff One', 'Staff Two', 'Tool'])
    expect(radio('Attendee (who attended the interview?)', 'Staff Two')).toHaveAttribute('aria-checked', 'true')
  })
})

describe('the checks the Edit dialog makes', () => {
  it('stops on a missing round and offers the full edit, where an admin sets it', async () => {
    await renderPanel()
    await waitFor(() => expect(screen.getByText('Ravi Testname')).toBeInTheDocument())
    fireEvent.click(quick('Ravi Testname', 'attended'))
    expect(within(sheet()).getByRole('alert')).toHaveTextContent('Interview round is missing. Update the round before changing the status.')
    fireEvent.click(radio('Interview feedback', 'Good'))
    fireEvent.change(within(sheet()).getByLabelText('Note'), { target: { value: 'Went well.' } })
    expect(save()).toBeDisabled()
    fireEvent.click(within(sheet()).getByRole('button', { name: 'Open full edit to set the round' }))
    await waitFor(() => expect(document.querySelector('form.ops-slot-modal')).not.toBeNull())
    expect(screen.queryByRole('dialog', { name: 'Record status' })).toBeNull()
    expect(posted()).toHaveLength(0)
  })

  it('tells a handler that only an admin sets the round', async () => {
    role = 'handler'
    await renderPanel()
    await waitFor(() => expect(screen.getByText('Ravi Testname')).toBeInTheDocument())
    fireEvent.click(quick('Ravi Testname', 'not attended'))
    expect(within(sheet()).getByRole('alert')).toHaveTextContent('Only an admin can set it')
  })

  it('stops on a missing resume and sends the upload to the full edit', async () => {
    await renderPanel()
    await waitFor(() => expect(screen.getByText('Meera Testname')).toBeInTheDocument())
    fireEvent.click(quick('Meera Testname', 'not attended'))
    expect(within(sheet()).getByRole('alert')).toHaveTextContent('Resume is missing. Upload the resume before changing the status.')
    fireEvent.change(within(sheet()).getByLabelText('Note'), { target: { value: 'No show.' } })
    expect(save()).toBeDisabled()
    expect(within(sheet()).getByRole('button', { name: 'Open full edit to upload the resume' })).toBeInTheDocument()
  })

  it('asks for a monitored Gmail before a Profile-wise L2 Attended, and not for Not attended', async () => {
    gmailActive = false
    await renderPanel()
    await waitFor(() => expect(screen.getByText('Kiran Testname')).toBeInTheDocument())
    fireEvent.click(quick('Kiran Testname', 'attended'))
    await waitFor(() => expect(within(sheet()).getByRole('alert')).toHaveTextContent('Attended needs at least one Gmail with Monitoring Active'))
    expect(calls.some(call => call.url.pathname === '/candidates/kiran/attended-gmail')).toBe(true)
    fireEvent.click(radio('Interview feedback', 'Good'))
    fireEvent.change(within(sheet()).getByLabelText('Note'), { target: { value: 'Went well.' } })
    expect(save()).toBeDisabled()
    fireEvent.click(radio('Status', /Not attended/))
    expect(within(sheet()).queryByRole('alert')).toBeNull()
    expect(save()).toBeEnabled()
  })

  it('lets a Profile-wise L2 Attended through once a Gmail is monitored', async () => {
    gmailActive = true
    await renderPanel()
    await waitFor(() => expect(screen.getByText('Kiran Testname')).toBeInTheDocument())
    fireEvent.click(quick('Kiran Testname', 'attended'))
    fireEvent.click(radio('Interview feedback', 'Excellent'))
    fireEvent.change(within(sheet()).getByLabelText('Note'), { target: { value: 'Strong round.' } })
    await waitFor(() => expect(save()).toBeEnabled())
    await act(async () => { fireEvent.click(save()) })
    await waitFor(() => expect(posted()).toHaveLength(1))
    expect(posted()[0].body).toMatchObject({ status: 'attended', feedback: 'excellent' })
  })
})

describe('closing', () => {
  it('closes on Escape and on Cancel without sending anything', async () => {
    await renderPanel()
    await waitFor(() => expect(screen.getByText('Asha Testname')).toBeInTheDocument())
    fireEvent.click(quick('Asha Testname', 'attended'))
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(screen.queryByRole('dialog', { name: 'Record status' })).toBeNull()
    fireEvent.click(quick('Asha Testname', 'attended'))
    fireEvent.click(within(sheet()).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('dialog', { name: 'Record status' })).toBeNull()
    expect(posted()).toHaveLength(0)
  })
})
