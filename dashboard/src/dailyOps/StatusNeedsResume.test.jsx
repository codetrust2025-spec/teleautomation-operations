/**
 * No resume, no status change (owner, 29 Nov).
 *
 * On the real Daily Ops panel: a Profile candidate with no resume stored
 * (`resume_missing` from the roster API) cannot have the interview status
 * changed in Edit interview slot. The dialog offers the resume upload itself;
 * it goes to the candidate's own resume route -- the same one Pending Works
 * uses -- and once it succeeds the status saves. The API side of the same
 * rule is tests/test_status_needs_resume.py.
 */
import React from 'react'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const auth = vi.hoisted(() => ({ role: 'admin', reference: '', enabled: true }))
vi.mock('../context/AuthContext.jsx', () => ({ useAuth: () => auth }))
vi.mock('../context/ConfirmContext.jsx', () => ({
  useConfirm: () => ({ confirm: vi.fn(async () => true) }),
}))

import { DailyOpsPanel } from './DailyOpsPanel.jsx'
import { editDialog, openRowEdit, saveButton, setAttendance, setNote } from './rowEditTestHelpers.js'

const MESSAGE = 'Resume is missing. Upload the resume before changing the status.'
const NOW = '2026-09-28T06:00:00Z'
let calls
let sent
let dailyRows
let resumeReply

function jsonResponse(body, ok = true) {
  return { ok, status: ok ? 200 : 400, headers: { get: () => 'application/json' }, json: async () => body }
}

function row(name, over = {}) {
  return {
    id: name, name, phone: '9000000001', date: '2026-09-28', time: '10:00', time_end: '11:00',
    technology: 'React JS', interview_round: 'L1', interview_attendee: 'Bhavana',
    interview_attendance_status: '', interview_attendance_remark: '', resume_missing: true, ...over,
  }
}

function mockFetch(rows) {
  calls = []
  sent = []
  dailyRows = rows
  vi.stubGlobal('fetch', vi.fn(async (input, init) => {
    const url = new URL(String(input), 'http://localhost')
    calls.push(url)
    if (init?.method === 'POST' && url.pathname.endsWith('/resumes')) {
      sent.push({ path: url.pathname, method: 'POST', file: init.body.get('file') })
      return jsonResponse(resumeReply, resumeReply.status === 'ok')
    }
    if (init?.method === 'PATCH' || init?.method === 'POST') {
      sent.push({ path: url.pathname, method: init.method, body: JSON.parse(init.body) })
      return jsonResponse({ status: 'ok' })
    }
    if (url.pathname.endsWith('/interviews/global')) {
      return jsonResponse({
        status: 'ok',
        interviews: { count: dailyRows.length, pending_count: dailyRows.length },
        available_months: [{ value: '2026-09', label: 'Sep 2026', count: dailyRows.length }],
        booking_overview: { total: dailyRows.length, by_candidate: [], by_level: [], by_technology: [] },
      })
    }
    if (url.pathname.endsWith('/interviews/daily')) {
      return jsonResponse({ status: 'ok', interviews: dailyRows, count: dailyRows.length })
    }
    if (url.pathname.endsWith('/interviews/monitor')) {
      return jsonResponse({ status: 'ok', interviews: [], count: 0, awaiting_interviews: [] })
    }
    return jsonResponse({ status: 'ok' })
  }))
}

async function renderPanel(firstName) {
  render(<DailyOpsPanel />)
  await waitFor(() => expect(calls.length).toBeGreaterThan(0))
  await act(async () => { await Promise.resolve() })
  fireEvent.click(screen.getByRole('button', { name: /^Filter interviews by date/ }))
  const todayBtn = document.querySelector('.ops-datepicker__day--today')
  if (todayBtn) fireEvent.click(todayBtn)
  await waitFor(() => expect(screen.getByText(firstName)).toBeInTheDocument())
}

const resumeInput = () => within(editDialog()).getByLabelText('Upload resume')
const attendanceCalls = () => sent.filter(call => call.path.endsWith('/interview-attendance'))

function chooseResume(name = 'Asha_Resume.pdf') {
  const file = new File(['%PDF-1.4'], name, { type: 'application/pdf' })
  fireEvent.change(resumeInput(), { target: { files: [file] } })
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  vi.setSystemTime(new Date(NOW))
  auth.role = 'admin'
  resumeReply = { status: 'ok', resume: { id: 'r1' } }
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('Edit interview slot on a Profile candidate with no resume', () => {
  it('holds the status change until a resume is uploaded, then saves it', async () => {
    mockFetch([row('Asha Testname')])
    await renderPanel('Asha Testname')
    openRowEdit('Asha Testname')

    setAttendance('cancelled')
    setNote('Client cancelled')
    expect(saveButton()).toBeDisabled()
    expect(within(editDialog()).getByRole('alert')).toHaveTextContent(MESSAGE)

    chooseResume()
    await waitFor(() => expect(within(editDialog()).getByRole('status')).toHaveTextContent('Asha_Resume.pdf'))
    const [upload] = sent.filter(call => call.path.endsWith('/resumes'))
    expect(upload.path).toBe('/candidates/Asha%20Testname/resumes')
    expect(upload.file.name).toBe('Asha_Resume.pdf')
    expect(within(editDialog()).queryByText(MESSAGE)).toBeNull()

    expect(saveButton()).not.toBeDisabled()
    await act(async () => { fireEvent.click(saveButton()) })
    await waitFor(() => expect(attendanceCalls()).toHaveLength(1))
    expect(attendanceCalls()[0].body.status).toBe('cancelled')
  })

  it('keeps the status held when the upload is refused, and says why', async () => {
    resumeReply = { status: 'error', message: 'This file does not look like a resume, so it was not saved.' }
    mockFetch([row('Asha Testname')])
    await renderPanel('Asha Testname')
    openRowEdit('Asha Testname')
    setAttendance('cancelled')
    setNote('Client cancelled')

    chooseResume('offer.pdf')
    await waitFor(() => expect(within(editDialog()).getByText(/does not look like a resume/)).toBeInTheDocument())
    expect(saveButton()).toBeDisabled()
    expect(attendanceCalls()).toHaveLength(0)
  })

  it('offers no resume field when the candidate already has one', async () => {
    mockFetch([row('Ravi Testname', { resume_missing: false })])
    await renderPanel('Ravi Testname')
    openRowEdit('Ravi Testname')
    expect(within(editDialog()).queryByLabelText('Upload resume')).toBeNull()
    setAttendance('cancelled')
    setNote('Client cancelled')
    expect(saveButton()).not.toBeDisabled()
  })
})
