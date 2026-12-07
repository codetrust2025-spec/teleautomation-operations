/**
 * Interview times are booked in IST, whatever zone the invite was in (P0,
 * 7 Dec 2026). A TCS invite read "Tue Dec 8, 2026 7am – 7:30am (UTC)" and the
 * form was filled 07:00 AM – 07:30 AM IST; it is 12:30 PM – 1:00 PM IST.
 *
 * The reader (features/ollama_invite_extract.apply_ist_conversion) now returns
 * the IST time with the invite's own beside it. The form fills the IST time,
 * says what the invite showed, and sends the invite's time with the booking. A
 * time written with no zone is not filled: a person who knows it is IST can say
 * so in one tap, and the booking records that they did.
 */
import React from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { SubmitSlotPage } from './SubmitSlotPage.jsx'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function upcomingDate(days = 7) {
  const date = new Date()
  date.setDate(date.getDate() + days)
  return date.toISOString().slice(0, 10)
}

const CLIENTS = [{ id: 'c-ira', name: 'Ira Testwala', needs_payment_proof: false, balance_due: 0 }]

// What the reader returns for the TCS invite: already IST, with the invite's own.
const CONVERTED = () => ({
  candidate_name: 'Ira Testwala', company: 'Tata Consultancy Services', interview_round: 'L1',
  interview_date: upcomingDate(), start_time: '12:30 PM', end_time: '01:00 PM',
  confidence_score: 95, manual_fields_required: false, auto_booking_safe: true,
  timezone: 'Asia/Kolkata', timezone_written: 'UTC', timezone_status: 'converted',
  timezone_note: 'The invite gives 8 Dec 2026, 7:00 AM – 7:30 AM UTC, which is 8 Dec 2026, 12:30 PM – 1:00 PM IST.',
  source_interview_date: upcomingDate(), source_start_time: '07:00 AM', source_end_time: '07:30 AM',
  source_timezone: 'UTC', timezone_confirmable: false,
  time_evidence: { status: 'converted', source_text: '8 Dec 2026, 7:00 AM – 7:30 AM UTC' },
  warnings: [],
})

// A clear reading with no zone written anywhere on the invite.
const BARE = () => ({
  candidate_name: 'Ira Testwala', company: 'Contoso Ltd', interview_round: 'L1',
  interview_date: upcomingDate(), start_time: '10:00 PM', end_time: '10:45 PM',
  confidence_score: 95, manual_fields_required: true, auto_booking_safe: false,
  timezone: '', timezone_written: '', timezone_status: 'needs_review', timezone_problem: 'missing',
  source_interview_date: upcomingDate(), source_start_time: '10:00 PM', source_end_time: '10:45 PM',
  source_timezone: '', timezone_confirmable: true,
  time_evidence: { status: 'needs_review', source_text: '10:00 PM – 10:45 PM' },
  warnings: ["The invite shows 10:00 PM – 10:45 PM but doesn't say which time zone that is, so it was not converted to IST. Check the invite and enter the IST time."],
})

function stubFetch(invite) {
  const calls = { confirms: [] }
  vi.stubGlobal('fetch', vi.fn((url, options) => {
    const target = String(url)
    const reply = body => Promise.resolve({ ok: true, status: 200, headers: { get: () => 'application/json' }, json: () => Promise.resolve(body) })
    if (target.includes('/payment-requirement')) return reply({ status: 'ok', service_type: 'profile_service', amount_due: 0, payment_required: false, re_service: true })
    if (target.includes('/extract-invite-ai')) return reply({ status: 'ok', success: true, data: invite })
    if (target.includes('/bookings/confirm')) {
      calls.confirms.push(options?.body)
      return reply({ status: 'ok', candidate: { name: 'Ira Testwala' } })
    }
    if (target.includes('/public/slots/booked')) return reply({ status: 'ok', slots: [] })
    return reply({ status: 'ok', candidates: CLIENTS })
  }))
  vi.stubGlobal('URL', { ...URL, createObjectURL: vi.fn(() => 'blob:x'), revokeObjectURL: vi.fn() })
  return calls
}

const inviteInput = () => [...document.querySelectorAll('input[type="file"]')].find(i => !i.multiple)
const plain = text => text.replace(/ /g, ' ')
const whenText = () => plain(document.querySelector('.sbs-when__button .sbs-when__value').textContent)

async function openAndRead(invite) {
  const calls = stubFetch(invite)
  render(<SubmitSlotPage />)
  const confirm = await screen.findByRole('button', { name: /Confirm booking/i })
  await waitFor(() => expect(globalThis.fetch).toHaveBeenCalled())
  Object.defineProperty(inviteInput(), 'files', { value: [new File(['x'], 'invite.jpg', { type: 'image/jpeg' })], configurable: true })
  fireEvent.change(inviteInput())
  await waitFor(() => expect(document.querySelector('.ai-node-progress')?.textContent || '').toMatch(/^✓/))
  return { confirm, calls }
}

describe('an invite written in another zone', () => {
  it('fills the IST time, says what the invite showed, and books the IST time with the invite\'s own', async () => {
    const { confirm, calls } = await openAndRead(CONVERTED())
    await waitFor(() => expect(whenText()).toMatch(/ · 12:30 PM – 01:00 PM$/))
    expect(screen.getByText(/7:00 AM – 7:30 AM UTC, which is .*12:30 PM – 1:00 PM IST/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: /The invite is in IST/ })).toBeNull()

    await waitFor(() => expect(confirm.disabled).toBe(false))
    fireEvent.click(confirm)
    await waitFor(() => expect(calls.confirms).toHaveLength(1))
    const body = calls.confirms[0]
    expect(body.get('time')).toBe('12:30')
    expect(body.get('time_end')).toBe('13:00')
    expect(body.get('source_date')).toBe(upcomingDate())
    expect(body.get('source_time')).toBe('07:00 AM')
    expect(body.get('source_time_end')).toBe('07:30 AM')
    expect(body.get('source_timezone')).toBe('UTC')
    expect(body.get('source_text')).toBe('8 Dec 2026, 7:00 AM – 7:30 AM UTC')
    expect(body.get('timezone_status')).toBe('converted')
    expect(body.get('timezone_confirmed_ist')).toBeNull()
  })
})

describe('an invite time written with no zone', () => {
  it('is not filled as IST, says why, and offers a person the choice', async () => {
    await openAndRead(BARE())
    await waitFor(() => expect(screen.getByText(/doesn't say which time zone that is/)).toBeTruthy())
    expect(whenText()).not.toMatch(/10:00 PM/)
    expect(screen.getByRole('button', { name: 'The invite is in IST: use 10:00 PM – 10:45 PM' })).toBeTruthy()
  })

  it('books the invite\'s clock as IST once a person confirms it, and records that they did', async () => {
    const { confirm, calls } = await openAndRead(BARE())
    fireEvent.click(await screen.findByRole('button', { name: /The invite is in IST/ }))
    await waitFor(() => expect(whenText()).toMatch(/ · 10:00 PM – 10:45 PM$/))
    expect(screen.queryByRole('button', { name: /The invite is in IST/ })).toBeNull()

    await waitFor(() => expect(confirm.disabled).toBe(false))
    fireEvent.click(confirm)
    await waitFor(() => expect(calls.confirms).toHaveLength(1))
    const body = calls.confirms[0]
    expect(body.get('time')).toBe('22:00')
    expect(body.get('time_end')).toBe('22:45')
    expect(body.get('source_time')).toBe('10:00 PM')
    expect(body.get('timezone_status')).toBe('needs_review')
    expect(body.get('timezone_confirmed_ist')).toBe('true')
  })
})
