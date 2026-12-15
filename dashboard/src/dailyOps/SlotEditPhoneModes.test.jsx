/**
 * Edit interview slot on a phone (owner, 14 Dec): the dialog opens on the
 * outcome -- Attendance and the fields the chosen outcome asks for -- with the
 * slot's own fields behind a pencil. Above 767px it is the full form, as before.
 * Driven through the real roster and dialog; names are invented.
 */
import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../context/AuthContext.jsx', () => ({
  useAuth: () => ({ role: 'admin', reference: '', enabled: false }),
}))
const confirmAnswer = { value: true }
const confirmSpy = vi.fn(async () => confirmAnswer.value)
vi.mock('../context/ConfirmContext.jsx', () => ({
  useConfirm: () => ({ confirm: confirmSpy }),
}))

import { InterviewRoster } from './InterviewRoster.jsx'
import { primeInterviewAttendees, resetInterviewAttendees } from './interviewAttendees.js'

const TODAY = '2026-09-15'
const PENCIL = 'Edit date, time, round and designation'

function jsonResponse(body) {
  return { ok: true, status: 200, headers: { get: () => 'application/json' }, json: async () => body }
}
function row(name, extra) {
  return {
    id: name, name, phone: '9000000001', date: TODAY, time: '19:05', time_end: '20:05',
    technology: 'Python', interview_round: 'L1', interview_attendee: '', service_type: 'round_wise',
    interview_attendance_status: '', interview_feedback: '', interview_attendance_remark: '',
    ...extra,
  }
}

let interviews = []
let writes = []

function phoneWidth(on) {
  vi.stubGlobal('matchMedia', query => ({
    matches: on && query === '(max-width: 767px)', media: query,
    addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {},
  }))
}

beforeEach(() => {
  // Daily Ops hands the roster the server's attendees before any dialog opens.
  primeInterviewAttendees({ attendee_options: ['Staff One', 'Staff Two', 'Tool'], default_attendee: 'Staff Two' })
  vi.useFakeTimers({ shouldAdvanceTime: true })
  vi.setSystemTime(new Date(`${TODAY}T06:00:00Z`))
  interviews = [row('Phone Person'), row('Attended Person', { interview_attendance_status: 'attended', interview_attendee: 'Staff Two', interview_feedback: 'good', interview_attendance_remark: 'Went well' }), row('No End Person', { time_end: '' })]
  writes = []
  confirmAnswer.value = true
  confirmSpy.mockClear()
  vi.stubGlobal('fetch', vi.fn(async (input, init = {}) => {
    const url = new URL(String(input), 'http://localhost')
    const method = (init.method || 'GET').toUpperCase()
    if (method !== 'GET') { writes.push({ method, path: url.pathname, body: init.body ? JSON.parse(init.body) : null }); return jsonResponse({ status: 'ok' }) }
    if (url.pathname.endsWith('/interviews/daily') || url.pathname.endsWith('/interviews/monitor')) {
      return jsonResponse({ status: 'ok', interviews, count: interviews.length })
    }
    if (url.pathname.endsWith('/interviews/filter-options')) {
      return jsonResponse({ status: 'ok', attendees: [], rounds: [], technologies: [], candidates: [] })
    }
    return jsonResponse({ status: 'ok' })
  }))
})

afterEach(() => {
  cleanup()
  resetInterviewAttendees()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

async function openEdit(name) {
  render(<InterviewRoster />)
  await screen.findByText(name)
  fireEvent.click(screen.getByText(name).closest('tr').querySelector('td[data-label="Date"]'))
  await screen.findByText('Edit interview slot')
  return document.querySelector('.ops-slot-modal')
}
const fieldLabels = dialog => [...dialog.querySelectorAll('.cand-modal-body .cand-field > .cand-field-label')].map(l => l.childNodes[0].textContent.trim())
const submitButton = dialog => dialog.querySelector('button[type=submit]')
async function pick(label, optionText) {
  fireEvent.click(screen.getByRole('combobox', { name: new RegExp(`^${label}`) }))
  fireEvent.mouseDown(await screen.findByRole('option', { name: new RegExp(`^${optionText}$`) }))
}

describe('above 767px the dialog is the full form, as before', () => {
  it('shows every field, Save changes and the Remove slot text button; no pencil', async () => {
    phoneWidth(false)
    const dialog = await openEdit('Phone Person')
    expect(fieldLabels(dialog)).toEqual(['Date', 'Start time', 'End time', 'Interview round', 'Technical Designation *', 'Attendance', 'Notes'])
    expect(submitButton(dialog).textContent).toBe('Save changes')
    expect(within(dialog).getByRole('button', { name: 'Remove slot' }).textContent).toBe('Remove slot')
    expect(within(dialog).queryByRole('button', { name: PENCIL })).toBeNull()
    expect(dialog.className).toBe('cand-modal ops-slot-modal')
  })
})

describe('on a phone the dialog opens on the outcome', () => {
  beforeEach(() => phoneWidth(true))

  it('shows the slot as a line with a pencil, Attendance, and Update Status', async () => {
    const dialog = await openEdit('Phone Person')
    expect(fieldLabels(dialog)).toEqual(['Slot', 'Attendance'])
    expect(dialog.querySelector('input[type=date]')).toBeNull()
    expect(within(dialog).getByRole('button', { name: PENCIL })).toBeTruthy()
    expect(dialog.querySelector('.ops-slot-summary__text').textContent).toContain('L1 · Python')
    expect(submitButton(dialog).textContent).toBe('Update Status')
    const trash = within(dialog).getByRole('button', { name: 'Remove slot' })
    expect(trash.querySelector('svg')).not.toBeNull()
    expect(trash.textContent).toBe('')
  })

  const STATUSES = {
    attended: ['Slot', 'Attendance', 'Attendee', 'Interview feedback', 'Notes'],
    not_attended: ['Slot', 'Attendance', 'Attendee', 'Notes'],
    technical_issue: ['Slot', 'Attendance', 'Attendee', 'Notes'],
    cancelled: ['Slot', 'Attendance', 'Notes'],
    rescheduled: ['Slot', 'Attendance', 'Notes'],
    released_for_reschedule: ['Slot', 'Attendance', 'Notes'],
    re_service: ['Slot', 'Attendance', 'Notes'],
  }
  for (const [status, labels] of Object.entries(STATUSES)) {
    it(`${status}: asks for its own fields, holds Update Status until they are filled, then records it`, async () => {
      const dialog = await openEdit('Phone Person')
      fireEvent.change(screen.getByLabelText('Attendance'), { target: { value: status } })
      expect(fieldLabels(dialog)).toEqual(labels)
      expect(submitButton(dialog).disabled).toBe(true)
      if (labels.includes('Interview feedback')) {
        fireEvent.change(screen.getByLabelText('Notes'), { target: { value: 'Synthetic note' } })
        expect(submitButton(dialog).disabled).toBe(true)
        await pick('Interview feedback', 'Good')
      } else {
        fireEvent.change(screen.getByLabelText('Notes'), { target: { value: 'Synthetic note' } })
      }
      expect(submitButton(dialog).disabled).toBe(false)
      fireEvent.click(submitButton(dialog))
      await waitFor(() => expect(writes.some(w => w.path.endsWith('/interview-attendance'))).toBe(true))
      const sent = writes.find(w => w.path.endsWith('/interview-attendance'))
      expect(sent.body.status).toBe(status)
      expect(sent.body.remark).toBe('Synthetic note')
      expect(writes.some(w => w.path.includes('/interviews/slots/'))).toBe(false)
    })
  }

  it('Pending (from Attended): nothing more is asked, and the stored outcome shows its feedback and note first', async () => {
    const dialog = await openEdit('Attended Person')
    expect(fieldLabels(dialog)).toEqual(['Slot', 'Attendance', 'Interview feedback', 'Notes'])
    fireEvent.change(screen.getByLabelText('Attendance'), { target: { value: '' } })
    // Nothing more is asked; the saved note stays in view, read-only, as on the full form.
    expect(fieldLabels(dialog)).toEqual(['Slot', 'Attendance', 'Notes'])
    expect(screen.getByLabelText('Notes').disabled).toBe(true)
    expect(screen.getByLabelText('Notes').value).toBe('Went well')
    expect(submitButton(dialog).disabled).toBe(false)
  })

  it('the pencil opens the slot fields, keeps the chosen outcome, and saves as Save changes', async () => {
    const dialog = await openEdit('Phone Person')
    fireEvent.change(screen.getByLabelText('Attendance'), { target: { value: 'cancelled' } })
    fireEvent.click(within(dialog).getByRole('button', { name: PENCIL }))
    expect(fieldLabels(dialog)).toEqual(['Date', 'Start time', 'End time', 'Interview round', 'Technical Designation *', 'Attendance', 'Notes'])
    expect(screen.getByLabelText('Attendance').value).toBe('cancelled')
    expect(submitButton(dialog).textContent).toBe('Save changes')
  })

  it('rescheduling: a new date and times save through the slot', async () => {
    const dialog = await openEdit('Phone Person')
    fireEvent.click(within(dialog).getByRole('button', { name: PENCIL }))
    fireEvent.change(dialog.querySelector('input[type=date]'), { target: { value: '2026-09-18' } })
    const [start, end] = dialog.querySelectorAll('input[type=time]')
    fireEvent.change(start, { target: { value: '14:00' } })
    fireEvent.change(end, { target: { value: '14:45' } })
    fireEvent.click(submitButton(dialog))
    await waitFor(() => expect(writes.some(w => w.method === 'PATCH')).toBe(true))
    const patch = writes.find(w => w.method === 'PATCH')
    expect(patch.body).toMatchObject({ date: '2026-09-18', time: '14:00', time_end: '14:45', technology: 'Python' })
  })

  it('a slot with no end time: Update Status opens the slot fields and says what is missing', async () => {
    const dialog = await openEdit('No End Person')
    fireEvent.click(submitButton(dialog))
    expect(await within(dialog).findByText('Please complete the date, start time and end time.')).toBeTruthy()
    expect(dialog.querySelector('input[type=date]')).not.toBeNull()
    expect(submitButton(dialog).textContent).toBe('Save changes')
    expect(writes).toEqual([])
  })

  it('Cancel closes without a request', async () => {
    const dialog = await openEdit('Phone Person')
    fireEvent.change(screen.getByLabelText('Attendance'), { target: { value: 'attended' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(document.querySelector('.ops-slot-modal')).toBeNull())
    expect(writes).toEqual([])
  })

  it('the trash icon asks the existing confirmation; declined keeps the dialog and sends nothing, confirmed deletes', async () => {
    confirmAnswer.value = false
    let dialog = await openEdit('Phone Person')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Remove slot' }))
    await waitFor(() => expect(confirmSpy).toHaveBeenCalledTimes(1))
    expect(confirmSpy.mock.calls[0][0]).toMatchObject({ title: 'Remove interview slot?', confirmLabel: 'Remove', variant: 'danger' })
    await waitFor(() => expect(document.activeElement).toBe(within(dialog).getByRole('button', { name: 'Remove slot' })))
    expect(document.querySelector('.ops-slot-modal')).toBe(dialog)
    expect(writes).toEqual([])
    cleanup()
    confirmAnswer.value = true
    dialog = await openEdit('Phone Person')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Remove slot' }))
    await waitFor(() => expect(writes.some(w => w.method === 'DELETE')).toBe(true))
    expect(writes.find(w => w.method === 'DELETE').path).toMatch(/\/interviews\/slots\/Phone%20Person$|\/interviews\/slots\/Phone Person$/)
  })

  it('drops the "Saving marks this interview" helper but keeps the round alert', async () => {
    const dialog = await openEdit('Phone Person')
    fireEvent.change(screen.getByLabelText('Attendance'), { target: { value: 'cancelled' } })
    expect(dialog.textContent).not.toMatch(/Saving marks this interview/)
    cleanup()
    interviews = [row('Round Person', { interview_round: '' })]
    const d2 = await openEdit('Round Person')
    expect(within(d2).getByRole('alert')).toBeTruthy()
    expect(within(d2).getByLabelText('Interview round')).toBeTruthy()
  })
})
