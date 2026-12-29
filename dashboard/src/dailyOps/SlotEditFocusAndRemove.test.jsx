/**
 * Edit interview slot (owner, 14 Dec), at every width:
 *  - keyboard focus stays in the dialog: it moves in on open, Tab and
 *    Shift+Tab wrap at either end, and it returns to the row on close;
 *  - declining "Remove interview slot?" (Cancel or Escape) returns to the
 *    same dialog with its unsaved values and mode, focus on the Remove
 *    control, and sends nothing; confirming still deletes.
 * Uses the real ConfirmProvider, so the nested confirm is the real one.
 * Names are invented; every request is answered here.
 */
import React from 'react'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../context/AuthContext.jsx', () => ({
  useAuth: () => ({ role: 'admin', reference: '', enabled: false }),
}))

import { ConfirmProvider } from '../context/ConfirmContext.jsx'
import { InterviewRoster } from './InterviewRoster.jsx'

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

let writes = []
function setPhone(on) {
  vi.stubGlobal('matchMedia', query => ({
    matches: on && query === '(max-width: 767px)', media: query,
    addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {},
  }))
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  vi.setSystemTime(new Date(`${TODAY}T06:00:00Z`))
  writes = []
  vi.stubGlobal('fetch', vi.fn(async (input, init = {}) => {
    const url = new URL(String(input), 'http://localhost')
    const method = (init.method || 'GET').toUpperCase()
    if (method !== 'GET') { writes.push({ method, path: url.pathname }); return jsonResponse({ status: 'ok' }) }
    if (url.pathname.endsWith('/interviews/daily') || url.pathname.endsWith('/interviews/monitor')) {
      return jsonResponse({ status: 'ok', interviews: [row('Focus Person')] })
    }
    if (url.pathname.endsWith('/interviews/filter-options')) {
      return jsonResponse({ status: 'ok', attendees: [], rounds: [], technologies: [], candidates: [] })
    }
    return jsonResponse({ status: 'ok' })
  }))
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

const dialog = () => document.querySelector('.ops-slot-modal')
const confirmCard = () => document.querySelector('.cm-card')
const rowEl = () => screen.getByText('Focus Person').closest('tr')

async function openEdit() {
  render(<ConfirmProvider><InterviewRoster /></ConfirmProvider>)
  await screen.findByText('Focus Person')
  const tr = rowEl()
  tr.focus()
  fireEvent.click(tr.querySelector('td[data-label="Date"]'))
  await screen.findByText('Edit interview slot')
  return tr
}
function focusables() {
  return [...dialog().querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])')]
    .filter(el => !el.disabled && !el.hidden && !el.closest('[hidden]') && el.type !== 'hidden')
}
const removeButton = () => within(dialog()).getByRole('button', { name: 'Remove slot' })

describe.each([['desktop', false], ['phone', true]])('Edit interview slot keyboard focus (%s)', (label, phone) => {
  beforeEach(() => setPhone(phone))

  it('moves focus into the dialog when it opens', async () => {
    await openEdit()
    expect(dialog().contains(document.activeElement)).toBe(true)
  })

  it('wraps Tab from the last control to the first, and Shift+Tab from the first to the last', async () => {
    await openEdit()
    const list = focusables()
    const first = list[0]
    const last = list[list.length - 1]
    last.focus()
    fireEvent.keyDown(last, { key: 'Tab' })
    expect(document.activeElement).toBe(first)
    fireEvent.keyDown(first, { key: 'Tab', shiftKey: true })
    expect(document.activeElement).toBe(last)
    // From the dialog itself (where focus lands on open) both directions stay inside.
    dialog().focus()
    fireEvent.keyDown(dialog(), { key: 'Tab', shiftKey: true })
    expect(document.activeElement).toBe(last)
    dialog().focus()
    fireEvent.keyDown(dialog(), { key: 'Tab' })
    expect(document.activeElement).toBe(first)
  })

  it('returns focus to the row when the dialog closes with Cancel or ×', async () => {
    const tr = await openEdit()
    fireEvent.click(within(dialog()).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(dialog()).toBeNull())
    expect(document.activeElement).toBe(tr)
    fireEvent.click(tr.querySelector('td[data-label="Date"]'))
    await screen.findByText('Edit interview slot')
    fireEvent.click(within(dialog()).getByRole('button', { name: 'Close' }))
    await waitFor(() => expect(dialog()).toBeNull())
    expect(document.activeElement).toBe(tr)
  })
})

describe.each([['desktop', false], ['phone', true]])('declining Remove interview slot (%s)', (label, phone) => {
  beforeEach(() => setPhone(phone))

  async function fillUnsaved() {
    if (phone) fireEvent.click(within(dialog()).getByRole('button', { name: PENCIL }))
    fireEvent.change(dialog().querySelector('input[type=date]'), { target: { value: '2026-09-19' } })
    fireEvent.change(within(dialog()).getByLabelText('Attendance'), { target: { value: 'cancelled' } })
    fireEvent.change(within(dialog()).getByLabelText('Notes'), { target: { value: 'Unsaved synthetic note' } })
  }
  function expectUnsavedKept() {
    expect(dialog()).not.toBeNull()
    expect(dialog().querySelector('input[type=date]').value).toBe('2026-09-19')
    expect(within(dialog()).getByLabelText('Attendance').value).toBe('cancelled')
    expect(within(dialog()).getByLabelText('Notes').value).toBe('Unsaved synthetic note')
    if (phone) expect(dialog().querySelector('button[type=submit]').textContent).toBe('Save changes')
  }

  for (const how of ['Cancel', 'Escape']) {
    it(`${how} on the confirmation returns to the same dialog with its unsaved values, focus on Remove, nothing sent`, async () => {
      await openEdit()
      await fillUnsaved()
      fireEvent.click(removeButton())
      await waitFor(() => expect(confirmCard()).not.toBeNull())
      expect(confirmCard().textContent).toContain('Remove interview slot?')
      // The nested confirmation takes focus; the edit dialog does not pull it back.
      await waitFor(() => expect(confirmCard().contains(document.activeElement)).toBe(true))
      if (how === 'Cancel') fireEvent.click(within(confirmCard()).getByRole('button', { name: 'Cancel' }))
      else fireEvent.keyDown(document.activeElement, { key: 'Escape' })
      await waitFor(() => expect(confirmCard()).toBeNull())
      await waitFor(() => expect(document.activeElement).toBe(removeButton()))
      expectUnsavedKept()
      expect(writes).toEqual([])
    })
  }

  it('confirming still removes the slot: one DELETE, nothing saved, the dialog closes', async () => {
    await openEdit()
    await fillUnsaved()
    fireEvent.click(removeButton())
    await waitFor(() => expect(confirmCard()).not.toBeNull())
    await act(async () => { fireEvent.click(within(confirmCard()).getByRole('button', { name: 'Remove' })) })
    await waitFor(() => expect(dialog()).toBeNull())
    expect(writes.map(w => w.method)).toEqual(['DELETE'])
    expect(writes[0].path).toMatch(/\/interviews\/slots\/Focus%20Person$/)
  })
})
