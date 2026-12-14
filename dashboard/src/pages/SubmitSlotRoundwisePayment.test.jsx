/**
 * Round-wise payment flow regression tests.
 *
 * Issue 1: Payment card depends on Profile roster match.
 *   A manually typed Round-wise candidate must see the payment card whenever
 *   the backend says payment is required, regardless of whether the name
 *   matches the Profile-roster candidates list.
 *
 * Issue 2: Payment proof context mismatch.
 *   The payment upload must carry service_type="round_wise", phone, technology,
 *   and interview_round so the proof is stored and retrieved correctly.
 */
import React from 'react'
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { SubmitSlotPage } from './SubmitSlotPage.jsx'

// Profile-service roster candidates — none of these are "venkat"
const PROFILE_CANDIDATES = [
  { id: 'c1', name: 'Aniket', technology: 'React JS', needs_payment_proof: true, balance_due: 20000 },
  { id: 'c2', name: 'Manu', technology: 'Java', needs_payment_proof: false, balance_due: 0 },
]

// Round-wise shows no price, minimum or pricing explanation, so the payment card
// is recognised by its upload hint. Asserting the absence of pricing text alone
// would pass whether or not the card was on screen.
const PAYMENT_UPLOAD = /^Upload screenshots$/

/** Nothing on the page states a price, a minimum or how the amount is set. */
function expectNoPricing(...amounts) {
  const text = document.body.textContent
  expect(text).not.toMatch(/finali[sz]ed|minimum|referrer and client|client discussion|payment due/i)
  for (const amount of ['5,000', ...amounts]) expect(text).not.toContain(amount)
}

/** Let an answer that has been requested land before asserting what it must not show. */
const settle = () => act(() => new Promise(resolve => setTimeout(resolve, 20)))

function screenshot(label) {
  return new File([label], `${label}.jpg`, { type: 'image/jpeg' })
}

/** An interview date that stays ahead of the clock.
 *
 * Confirm is disabled for a past date, so a hardcoded one turns into a silent
 * failure the day it expires: the click lands on a disabled button and nothing
 * is submitted.
 */
function upcomingDate() {
  const date = new Date()
  date.setDate(date.getDate() + 7)
  return date.toISOString().slice(0, 10)
}

function attach(input, files) {
  Object.defineProperty(input, 'files', { value: files, configurable: true })
  fireEvent.change(input)
}

function inviteFileInput() {
  return [...document.querySelectorAll('input[type="file"]')].find(input => !input.multiple)
}

function stubFetch({ paymentRequirementOverride, uploadReply, confirmReply, confirmFailure } = {}) {
  const calls = { uploads: [], confirms: [], paymentRequirementCalls: [] }
  vi.stubGlobal('fetch', vi.fn((url, options) => {
    const target = String(url)
    const reply = body => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) })

    if (target.includes('/public/slots/payment-requirement')) {
      calls.paymentRequirementCalls.push(target)
      return reply(paymentRequirementOverride || { status: 'ok', service_type: 'round_wise', amount_due: 5000, payment_required: true, re_service: false })
    }
    if (target.includes('/public/slots/payment-proof')) {
      calls.uploads.push(options.body)
      return reply(uploadReply || {
        status: 'ok', proof_ids: ['proof-rw-1'], verified_total: 5000,
        remaining_due: 0, amount_due: 5000, payment_complete: true,
        rejected: [], ai_extractions: [{ is_payment_screenshot: true, amount: 5000, verified: true, utr_number: '123456789012' }],
      })
    }
    if (target.includes('/extract-invite-ai')) {
      return reply({ status: 'ok', success: true, data: { interview_date: upcomingDate(), start_time: '03:00 PM', company: 'Capgemini', confidence_score: 92 } })
    }
    if (target.includes('/bookings/confirm')) {
      calls.confirms.push(options.body)
      if (confirmFailure) {
        return Promise.resolve({ ok: false, status: 400, json: () => Promise.resolve(confirmFailure) })
      }
      return reply(confirmReply || { status: 'ok', candidate: { name: 'venkat' } })
    }
    if (target.includes('/public/slots/booked')) return reply({ status: 'ok', slots: [] })
    return reply({ status: 'ok', candidates: PROFILE_CANDIDATES })
  }))
  vi.stubGlobal('URL', { ...URL, createObjectURL: vi.fn(() => 'blob:x'), revokeObjectURL: vi.fn() })
  return calls
}

async function chooseRoundWise() {
  render(<SubmitSlotPage />)
  fireEvent.click(await screen.findByRole('button', { name: /profile service/i }))
  fireEvent.click(await screen.findByText('Round-wise'))
}

describe('Round-wise payment — non-roster candidate gets payment card', () => {
  beforeEach(() => { vi.restoreAllMocks() })
  afterEach(() => { cleanup(); vi.unstubAllGlobals() })

  it('shows payment card for a manually typed name not in roster', async () => {
    const calls = stubFetch()
    await chooseRoundWise()

    // Type a name not in roster
    fireEvent.change(screen.getByPlaceholderText(/type client name/i), { target: { value: 'venkat' } })

    // Payment card must appear: the upload section, with no pricing in it
    expect(await screen.findByText(PAYMENT_UPLOAD)).toBeTruthy()
    await waitFor(() => expect(calls.paymentRequirementCalls.length).toBeGreaterThan(0))
    await settle()
    expect(screen.getByText(PAYMENT_UPLOAD)).toBeTruthy()
    expectNoPricing()
  })

  it('does not show the amount the backend requires', async () => {
    const calls = stubFetch({ paymentRequirementOverride: { status: 'ok', service_type: 'round_wise', amount_due: 9000, payment_required: true, re_service: false } })
    await chooseRoundWise()

    fireEvent.change(screen.getByPlaceholderText(/type client name/i), { target: { value: 'New Candidate' } })

    // The backend still decides and enforces the amount; the page never repeats it.
    expect(await screen.findByText(PAYMENT_UPLOAD)).toBeTruthy()
    await waitFor(() => expect(calls.paymentRequirementCalls.length).toBeGreaterThan(0))
    await settle()
    expectNoPricing('9,000')
  })

  it('roster candidate still gets correct behavior (profile service)', async () => {
    stubFetch()
    render(<SubmitSlotPage />)

    // Profile service is default — type a name from the roster
    const nameInput = await screen.findByLabelText('Profile Service candidate')
    fireEvent.change(nameInput, { target: { value: 'Aniket' } })
    fireEvent.click(await screen.findByRole('option', { name: 'Aniket' }))

    // Profile-service candidate with balance_due > 0 shows payment card
    expect(await screen.findByText(/payment due/i)).toBeTruthy()
    expect(screen.getAllByText(/₹20,000/).length).toBeGreaterThan(0)
  })

  it('waiver/no-payment path still works (re-service eligible)', async () => {
    stubFetch({ paymentRequirementOverride: { status: 'ok', service_type: 'round_wise', amount_due: 0, payment_required: false, re_service: true } })
    await chooseRoundWise()

    fireEvent.change(screen.getByPlaceholderText(/type client name/i), { target: { value: 'Waived Candidate' } })

    // Payment card should NOT appear for waived candidate
    await waitFor(() => {
      expect(screen.queryByText(PAYMENT_UPLOAD)).toBeNull()
    })
  })
})

describe('Round-wise payment — upload carries correct service_type', () => {
  beforeEach(() => { vi.restoreAllMocks() })
  afterEach(() => { cleanup(); vi.unstubAllGlobals() })

  it('sends service_type=round_wise and phone/technology/interview_round with payment upload', async () => {
    const calls = stubFetch()
    await chooseRoundWise()

    // Fill out all round-wise fields
    fireEvent.change(screen.getByPlaceholderText(/type client name/i), { target: { value: 'venkat' } })
    fireEvent.change(screen.getByPlaceholderText(/10-digit phone number/i), { target: { value: '9000000101' } })
    const tech = screen.getByPlaceholderText(/choose or type the designation/i)
    fireEvent.change(tech, { target: { value: 'Java' } })
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'L1' } })

    // Payment card should be visible
    expect(await screen.findByText(PAYMENT_UPLOAD)).toBeTruthy()

    // Attach payment screenshot
    const payInput = [...document.querySelectorAll('input[type="file"]')].find(input => input.multiple)
    attach(payInput, [screenshot('payment-proof')])

    await waitFor(() => expect(calls.uploads).toHaveLength(1))
    const uploadBody = calls.uploads[0]
    expect(uploadBody.get('service_type')).toBe('round_wise')
    expect(uploadBody.get('phone')).toBe('9000000101')
    expect(uploadBody.get('technology')).toBe('Java')
    expect(uploadBody.get('interview_round')).toBe('L1')
  })

  it('sends each identity field exactly once', async () => {
    // FormData.append appends; it does not replace. A reconcile once left two
    // blocks writing these same four fields, and because the last value wins
    // the second silently decided the request. Harmless while both agreed, but
    // it is the same two-places-disagree shape as the bug the fields fix.
    const calls = stubFetch()
    await chooseRoundWise()

    fireEvent.change(screen.getByPlaceholderText(/type client name/i), { target: { value: 'venkat' } })
    fireEvent.change(screen.getByPlaceholderText(/10-digit phone number/i), { target: { value: '9000000101' } })
    fireEvent.change(screen.getByPlaceholderText(/choose or type the designation/i), { target: { value: 'Java' } })
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'L1' } })
    expect(await screen.findByText(PAYMENT_UPLOAD)).toBeTruthy()

    attach([...document.querySelectorAll('input[type="file"]')].find(input => input.multiple), [screenshot('payment-proof')])
    await waitFor(() => expect(calls.uploads).toHaveLength(1))

    const uploadBody = calls.uploads[0]
    for (const field of ['service_type', 'phone', 'technology', 'interview_round']) {
      expect(uploadBody.getAll(field)).toHaveLength(1)
    }
  })

  it('profile service upload sends service_type=profile_service (no phone/tech)', async () => {
    const calls = stubFetch()
    render(<SubmitSlotPage />)

    // Profile service is default
    const nameInput = await screen.findByLabelText('Profile Service candidate')
    fireEvent.change(nameInput, { target: { value: 'Aniket' } })
    fireEvent.click(await screen.findByRole('option', { name: 'Aniket' }))

    expect(await screen.findByText(/payment due/i)).toBeTruthy()
    const payInput = [...document.querySelectorAll('input[type="file"]')].find(input => input.multiple)
    attach(payInput, [screenshot('payment-proof')])

    await waitFor(() => expect(calls.uploads).toHaveLength(1))
    const uploadBody = calls.uploads[0]
    expect(uploadBody.get('service_type')).toBe('profile_service')
    // No phone/technology/interview_round for profile service
    expect(uploadBody.get('phone')).toBeNull()
  })

  it('technology is included in confirm payload', async () => {
    const calls = stubFetch()
    await chooseRoundWise()

    fireEvent.change(screen.getByPlaceholderText(/type client name/i), { target: { value: 'venkat' } })
    fireEvent.change(screen.getByPlaceholderText(/10-digit phone number/i), { target: { value: '9000000101' } })
    fireEvent.change(screen.getByPlaceholderText(/choose or type the designation/i), { target: { value: 'Python' } })
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'L2' } })

    // Upload payment
    const payInput = [...document.querySelectorAll('input[type="file"]')].find(input => input.multiple)
    attach(payInput, [screenshot('pay')])
    await screen.findByText(/payment verified/i)

    // Upload invite
    const inviteInput = inviteFileInput()
    attach(inviteInput, [screenshot('invite')])
    await waitFor(() => expect(document.querySelector(".ai-node-progress--active")).toBeNull())

    // Submit
    fireEvent.click(screen.getByRole('button', { name: /confirm booking/i }))
    await waitFor(() => expect(calls.confirms).toHaveLength(1))

    const confirmBody = calls.confirms[0]
    expect(confirmBody.get('service_type')).toBe('round_wise')
    expect(confirmBody.get('phone')).toBe('9000000101')
    expect(confirmBody.get('technology')).toBe('Python')
    expect(confirmBody.get('interview_round')).toBe('L2')
    expect(confirmBody.get('payment_proof_ids')).toBe('proof-rw-1')
  })

  it('technology required validation fires on the field', async () => {
    stubFetch()
    await chooseRoundWise()

    fireEvent.change(screen.getByPlaceholderText(/type client name/i), { target: { value: 'venkat' } })
    fireEvent.change(screen.getByPlaceholderText(/10-digit phone number/i), { target: { value: '9000000101' } })
    // Do NOT type a technology
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'L1' } })

    // Upload payment
    const payInput = [...document.querySelectorAll('input[type="file"]')].find(input => input.multiple)
    attach(payInput, [screenshot('pay')])
    await screen.findByText(/payment verified/i)

    // Upload invite
    const inviteInput = inviteFileInput()
    attach(inviteInput, [screenshot('invite')])
    await waitFor(() => expect(document.querySelector(".ai-node-progress--active")).toBeNull())

    fireEvent.click(screen.getByRole('button', { name: /confirm booking/i }))

    // Technology validation error on the field
    // Wording changed with sequential validation; the field-level
    // assertion is the point and is unchanged.
    expect(await screen.findByText(/choose the Technical Designation for this interview/i)).toBeTruthy()
  })

  it('invite auto-fills technology', async () => {
    stubFetch()
    vi.stubGlobal('fetch', vi.fn((url) => {
      const target = String(url)
      const reply = body => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) })
      if (target.includes('/extract-invite-ai')) {
        return reply({ status: 'ok', success: true, data: { interview_date: upcomingDate(), start_time: '03:00 PM', technology: 'React Native', company: 'Capgemini', confidence_score: 92 } })
      }
      if (target.includes('/public/slots/payment-requirement')) {
        return reply({ status: 'ok', service_type: 'round_wise', amount_due: 5000, payment_required: true, re_service: false })
      }
      if (target.includes('/public/slots/booked')) return reply({ status: 'ok', slots: [] })
      return reply({ status: 'ok', candidates: PROFILE_CANDIDATES })
    }))

    await chooseRoundWise()
    const inviteInput = inviteFileInput()
    attach(inviteInput, [screenshot('invite')])

    await waitFor(() =>
      expect(screen.getByPlaceholderText(/choose or type the designation/i).value).toBe('React Native'))
  })

  it('manually entered technology survives later invite re-read', async () => {
    stubFetch()
    // Override fetch specifically for this test
    vi.stubGlobal('fetch', vi.fn((url) => {
      const target = String(url)
      const reply = body => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) })
      if (target.includes('/extract-invite-ai')) {
        return reply({ status: 'ok', success: true, data: { interview_date: upcomingDate(), start_time: '03:00 PM', technology: 'Overwritten Tech', company: 'Capgemini', confidence_score: 92 } })
      }
      if (target.includes('/public/slots/payment-requirement')) {
        return reply({ status: 'ok', service_type: 'round_wise', amount_due: 5000, payment_required: true, re_service: false })
      }
      if (target.includes('/public/slots/booked')) return reply({ status: 'ok', slots: [] })
      return reply({ status: 'ok', candidates: PROFILE_CANDIDATES })
    }))

    await chooseRoundWise()
    const tech = screen.getByPlaceholderText(/choose or type the designation/i)
    fireEvent.change(tech, { target: { value: 'Golang' } })

    // Now upload invite which tries to set a different technology
    const inviteInput = inviteFileInput()
    attach(inviteInput, [screenshot('invite')])

    await waitFor(() => expect(document.querySelector(".ai-node-progress--active")).toBeNull())
    // The manually typed technology must survive
    expect(tech.value).toBe('Golang')
  })
})

describe('Round-wise booking form — Confirm button gating and compact layout', () => {
  beforeEach(() => { vi.restoreAllMocks() })
  afterEach(() => { cleanup(); vi.unstubAllGlobals() })

  it('completed Round-wise form enables Confirm booking button and submits cleanly', async () => {
    const calls = stubFetch({
      uploadReply: {
        status: 'ok',
        proof_ids: ['proof-1', 'proof-2', 'proof-3'],
        verified_total: 5000,
        remaining_due: 0,
        amount_due: 5000,
        payment_complete: true,
        rejected: [],
        ai_extractions: [
          { is_payment_screenshot: true, amount: 2000, verified: true, utr_number: '2001', payment_app: 'PhonePe', payment_date: '2026-08-18' },
          { is_payment_screenshot: true, amount: 2000, verified: true, utr_number: '2002', payment_app: 'PhonePe', payment_date: '2026-08-18' },
          { is_payment_screenshot: true, amount: 1000, verified: true, utr_number: '1001', payment_app: 'PhonePe', payment_date: '2026-08-18' },
        ],
      }
    })

    await chooseRoundWise()

    // 1. Fill client name
    fireEvent.change(screen.getByPlaceholderText(/type client name/i), { target: { value: 'Ravinder Candidate' } })

    // 2. Fill candidate phone
    fireEvent.change(screen.getByPlaceholderText(/10-digit phone number/i), { target: { value: '9876543210' } })

    // 3. Choose technology
    fireEvent.change(screen.getByPlaceholderText(/choose or type the designation/i), { target: { value: 'Java Backend' } })

    // 4. Choose interview round
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'L1' } })

    // 5. Upload 3 payment screenshots
    const payInput = [...document.querySelectorAll('input[type="file"]')].find(input => input.multiple)
    attach(payInput, [screenshot('receipt-1'), screenshot('receipt-2'), screenshot('receipt-3')])

    await screen.findByText(/payment verified/i)
    // One green result for the payment, listing every receipt it verified.
    const result = document.querySelector('.sbs-pay-result')
    expect(result.textContent).toMatch(/UTR 2001/)
    expect(result.textContent).toMatch(/UTR 2002/)
    expect(result.textContent).toMatch(/UTR 1001/)
    // Payment is done, but the invite has not been read yet. Confirm stays
    // enabled (24 Nov); a click asks for the invite and books nothing.
    expect(screen.getByRole('button', { name: /confirm booking/i }).disabled).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: /confirm booking/i }))
    expect(await screen.findByText('Attach the interview invite screenshot.')).toBeTruthy()
    expect(calls.confirms).toHaveLength(0)

    // 6. Upload invite screenshot
    const inviteInput = inviteFileInput()
    attach(inviteInput, [screenshot('invite')])

    await waitFor(() => expect(document.querySelector(".ai-node-progress--active")).toBeNull())

    // 7. The invite is read (its status line says so; what it read is no longer
    // shown back, it is booked: see the time asserted below)
    expect(document.querySelector('.ai-node-progress').textContent).toMatch(/^✓/)

    // 8. Verify Confirm button is ENABLED
    const confirmBtn = screen.getByRole('button', { name: /confirm booking/i })
    expect(confirmBtn.disabled).toBe(false)

    // 9. Click Confirm booking and verify submission
    fireEvent.click(confirmBtn)
    await waitFor(() => expect(calls.confirms).toHaveLength(1))

    const confirmBody = calls.confirms[0]
    expect(confirmBody.get('name')).toBe('Ravinder Candidate')
    expect(confirmBody.get('service_type')).toBe('round_wise')
    expect(confirmBody.get('phone')).toBe('9876543210')
    expect(confirmBody.get('technology')).toBe('Java Backend')
    expect(confirmBody.get('time')).toBe('15:00')        // the 03:00 PM the invite showed
    expect(confirmBody.get('interview_round')).toBe('L1')
    expect(confirmBody.get('payment_proof_ids')).toBe('proof-1,proof-2,proof-3')
  })

  it('a past detected date is refused on click and books once corrected', async () => {
    const yesterday = new Date()
    yesterday.setDate(yesterday.getDate() - 1)
    const yesterdayIso = yesterday.toISOString().slice(0, 10)

    stubFetch()
    // Override invite extraction to return a past date (yesterday)
    vi.stubGlobal('fetch', vi.fn((url) => {
      const target = String(url)
      const reply = body => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) })
      if (target.includes('/extract-invite-ai')) {
        return reply({ status: 'ok', success: true, data: { interview_date: yesterdayIso, start_time: '03:00 PM', confidence_score: 90 } })
      }
      if (target.includes('/public/slots/payment-proof')) {
        return reply({
          status: 'ok', proof_ids: ['proof-rw-1'], verified_total: 5000, remaining_due: 0, amount_due: 5000,
          payment_complete: true, rejected: [], ai_extractions: [{ is_payment_screenshot: true, amount: 5000, verified: true }],
        })
      }
      if (target.includes('/public/slots/payment-requirement')) {
        return reply({ status: 'ok', service_type: 'round_wise', amount_due: 5000, payment_required: true, re_service: false })
      }
      if (target.includes('/public/slots/booked')) return reply({ status: 'ok', slots: [] })
      return reply({ status: 'ok', candidates: PROFILE_CANDIDATES })
    }))

    await chooseRoundWise()

    fireEvent.change(screen.getByPlaceholderText(/type client name/i), { target: { value: 'venkat' } })
    fireEvent.change(screen.getByPlaceholderText(/10-digit phone number/i), { target: { value: '9000000101' } })
    fireEvent.change(screen.getByPlaceholderText(/choose or type the designation/i), { target: { value: 'Python' } })
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'L1' } })

    fireEvent.change(screen.getByLabelText('Company'), { target: { value: 'Contoso Ltd' } })

    // Payment verified first, so the date is the only thing left to correct.
    attach([...document.querySelectorAll('input[type="file"]')].find(input => input.multiple), [screenshot('pay')])
    await screen.findByText(/payment verified/i)

    // Upload invite with past date (yesterday)
    const inviteInput = [...document.querySelectorAll('input[type="file"]')].find(input => !input.multiple)
    attach(inviteInput, [screenshot('past-invite')])

    await waitFor(() => expect(document.querySelector(".ai-node-progress--active")).toBeNull())

    // Manual date fields must be visible because date is in the past
    expect(screen.getByText(/interview date is in the past/i)).toBeTruthy()
    const confirmBtn = screen.getByRole('button', { name: /confirm booking/i })
    // Always enabled (24 Nov): a click says the date is in the past.
    expect(confirmBtn.disabled).toBe(false)
    fireEvent.click(confirmBtn)
    await waitFor(() => expect(screen.getAllByRole('alert').map(a => a.textContent).join(' | ')).toMatch(/interview date is in the past/i))

    // User corrects date to an upcoming date, in the Interview date & time picker
    fireEvent.click(document.querySelector('.sbs-when__button'))
    const dateInput = document.querySelector('input[type="date"]')
    expect(dateInput).toBeTruthy()
    fireEvent.change(dateInput, { target: { value: upcomingDate() } })

    // Once corrected to an upcoming date, button is enabled
    await waitFor(() => {
      expect(confirmBtn.disabled).toBe(false)
      expect(screen.queryByText(/interview date is in the past/i)).toBeNull()
    })
  })
})

describe('Round-wise payment — no pricing is shown', () => {
  beforeEach(() => { vi.restoreAllMocks() })
  afterEach(() => { cleanup(); vi.unstubAllGlobals() })

  it('an instalment reports what was paid and nothing about what remains', async () => {
    stubFetch({
      uploadReply: {
        status: 'ok', proof_ids: ['proof-rw-1'], verified_total: 2000,
        remaining_due: 3000, amount_due: 5000, payment_complete: false,
        rejected: [], ai_extractions: [{ is_payment_screenshot: true, amount: 2000, verified: true, utr_number: '123456789012' }],
      },
    })
    await chooseRoundWise()
    fireEvent.change(screen.getByPlaceholderText(/type client name/i), { target: { value: 'venkat' } })
    // A round-wise proof is filed under the phone, so the upload waits for it.
    fireEvent.change(screen.getByPlaceholderText(/10-digit phone number/i), { target: { value: '9000000101' } })

    attach([...document.querySelectorAll('input[type="file"]')].find(input => input.multiple), [screenshot('payment-proof')])

    expect(await screen.findByText('₹2,000 verified so far')).toBeTruthy()
    expect(screen.queryByText(/still to upload|more to reach/i)).toBeNull()
    expectNoPricing('3,000')
    // Still short, so the upload stays open for the rest of the payment.
    expect(screen.getByText(PAYMENT_UPLOAD)).toBeTruthy()
  })

  it('a refused confirmation does not repeat the fee the server names', async () => {
    // The candidate paid ₹6,000, so any "5,000" on screen could only have come
    // from the server's refusal.
    const calls = stubFetch({
      uploadReply: {
        status: 'ok', proof_ids: ['proof-rw-1'], verified_total: 6000,
        remaining_due: 0, amount_due: 5000, payment_complete: true,
        rejected: [], ai_extractions: [{ is_payment_screenshot: true, amount: 6000, verified: true, utr_number: '123456789012' }],
      },
      confirmFailure: {
        status: 'error', payment_due: true, balance_due: 5000, amount_due: 5000,
        message: '₹5,000 payment is pending for venkat. Upload your payment screenshot first, then book the interview slot.',
      },
    })
    await chooseRoundWise()

    fireEvent.change(screen.getByPlaceholderText(/type client name/i), { target: { value: 'venkat' } })
    fireEvent.change(screen.getByPlaceholderText(/10-digit phone number/i), { target: { value: '9000000101' } })
    fireEvent.change(screen.getByPlaceholderText(/choose or type the designation/i), { target: { value: 'Java' } })
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'L1' } })

    attach([...document.querySelectorAll('input[type="file"]')].find(input => input.multiple), [screenshot('pay')])
    await screen.findByText(/payment verified/i)

    attach(inviteFileInput(), [screenshot('invite')])
    await waitFor(() => expect(document.querySelector(".ai-node-progress--active")).toBeNull())

    fireEvent.click(screen.getByRole('button', { name: /confirm booking/i }))
    await waitFor(() => expect(calls.confirms).toHaveLength(1))

    expect(await screen.findByText('Upload and verify the payment screenshot to continue.')).toBeTruthy()
    expectNoPricing()
  })
})
