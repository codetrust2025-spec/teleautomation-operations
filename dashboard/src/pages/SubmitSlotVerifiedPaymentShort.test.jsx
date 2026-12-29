/**
 * A verified payment that does not cover the booking is not a missing screenshot.
 *
 * A round-wise candidate's receipt was verified ("₹2,000 verified so far" on
 * the card), and pressing Confirm booking said "Attach the payment screenshot."
 * beside it. The form had one answer for "no proof yet" and "verified proofs
 * short of what the booking needs", so the candidate was sent to upload a
 * receipt the server had already verified -- which the duplicate check then
 * refuses, so the form could never be completed.
 *
 * These drive the real form: the real inputs, the upload the server answers
 * and the Confirm click. The amount owed is still the server's to decide and
 * the page still never names it. Every value here is synthetic.
 */
import React from 'react'
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { SubmitSlotPage } from './SubmitSlotPage.jsx'

const SHORT = 'The verified payment does not cover this booking yet. Attach the screenshot of the remaining payment.'

function screenshot(label) {
  return new File([label], `${label}.jpg`, { type: 'image/jpeg' })
}

function upcomingDate() {
  const date = new Date()
  date.setDate(date.getDate() + 7)
  return date.toISOString().slice(0, 10)
}

function attach(input, files) {
  Object.defineProperty(input, 'files', { value: files, configurable: true })
  fireEvent.change(input)
}

const paymentInput = () => [...document.querySelectorAll('input[type="file"]')].find(input => input.multiple)
const inviteInput = () => [...document.querySelectorAll('input[type="file"]')].find(input => !input.multiple)

/** A verified instalment, as /public/slots/payment-proof answers it. */
function verifiedUpload(amount, { complete, proofIds = ['proof-a'] }) {
  return {
    status: 'ok', proof_ids: proofIds, verified_total: amount,
    remaining_due: complete ? 0 : 5000 - amount, amount_due: 5000, payment_complete: complete,
    rejected: [],
    ai_extractions: [{ is_payment_screenshot: true, amount, verified: true, utr_number: '700000000101' }],
  }
}

function stubFetch({ uploads, confirmFailure } = {}) {
  const calls = { uploads: [], confirms: [] }
  vi.stubGlobal('fetch', vi.fn((url, options) => {
    const target = String(url)
    const reply = body => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) })
    if (target.includes('/public/slots/payment-requirement')) {
      return reply({ status: 'ok', service_type: 'round_wise', amount_due: 5000, payment_required: true, re_service: false })
    }
    if (target.includes('/public/slots/payment-proof')) {
      calls.uploads.push(options.body)
      return reply(uploads[calls.uploads.length - 1])
    }
    if (target.includes('/extract-invite-ai')) {
      return reply({ status: 'ok', success: true, data: { interview_date: upcomingDate(), start_time: '03:00 PM', company: 'Example Systems', confidence_score: 92 } })
    }
    if (target.includes('/bookings/confirm')) {
      calls.confirms.push(options.body)
      if (confirmFailure) return Promise.resolve({ ok: false, status: 400, json: () => Promise.resolve(confirmFailure) })
      return reply({ status: 'ok', candidate: { name: 'Test Candidate' } })
    }
    if (target.includes('/public/slots/booked')) return reply({ status: 'ok', slots: [] })
    return reply({ status: 'ok', candidates: [] })
  }))
  vi.stubGlobal('URL', { ...URL, createObjectURL: vi.fn(() => 'blob:x'), revokeObjectURL: vi.fn() })
  return calls
}

/** A complete round-wise form, payment attached, invite read. */
async function fillRoundWise(expectedLine) {
  render(<SubmitSlotPage />)
  fireEvent.click(await screen.findByRole('button', { name: /profile service/i }))
  fireEvent.click(await screen.findByText('Round-wise'))
  fireEvent.change(screen.getByPlaceholderText(/type client name/i), { target: { value: 'Test Candidate' } })
  fireEvent.change(screen.getByPlaceholderText(/10-digit phone number/i), { target: { value: '9000000101' } })
  fireEvent.change(screen.getByPlaceholderText(/choose or type the designation/i), { target: { value: 'Java' } })
  fireEvent.change(screen.getByRole('combobox'), { target: { value: 'L2' } })
  attach(paymentInput(), [screenshot('pay')])
  await screen.findByText(expectedLine)
  attach(inviteInput(), [screenshot('invite')])
  await waitFor(() => expect(document.querySelector('.ai-node-progress--active')).toBeNull())
}

/** Neither the fee nor what remains of it is on the page. */
function expectNoPricing() {
  const text = document.body.textContent
  expect(text).not.toMatch(/minimum|finali[sz]ed|referrer and client|payment due/i)
  for (const amount of ['5,000', '3,000']) expect(text).not.toContain(amount)
}

describe('Submit slot — a verified payment short of the booking', () => {
  beforeEach(() => { vi.restoreAllMocks() })
  afterEach(() => { cleanup(); vi.unstubAllGlobals() })

  it('says the rest of the payment is missing, not the screenshot', async () => {
    const calls = stubFetch({ uploads: [verifiedUpload(2000, { complete: false })] })
    await fillRoundWise('₹2,000 verified so far')

    fireEvent.click(screen.getByRole('button', { name: /confirm booking/i }))

    expect(await screen.findByText(SHORT)).toBeTruthy()
    expect(screen.queryByText('Attach the payment screenshot.')).toBeNull()
    // The server's rule still holds: nothing is booked on a short payment.
    expect(calls.confirms).toHaveLength(0)
    // The upload stays open for the remaining payment, and no price is named.
    expect(paymentInput()).toBeTruthy()
    expectNoPricing()
  })

  it('books once the remaining payment brings the verified total up to the booking', async () => {
    const calls = stubFetch({
      uploads: [
        verifiedUpload(2000, { complete: false }),
        verifiedUpload(5000, { complete: true, proofIds: ['proof-a', 'proof-b'] }),
      ],
    })
    await fillRoundWise('₹2,000 verified so far')

    attach(paymentInput(), [screenshot('pay-2')])
    await screen.findByText(/payment verified/i)
    // The first receipt is sent back with the second, never asked for again.
    expect(calls.uploads[1].get('existing_proof_ids')).toBe('proof-a')

    fireEvent.click(screen.getByRole('button', { name: /confirm booking/i }))
    await waitFor(() => expect(calls.confirms).toHaveLength(1))
    expect(calls.confirms[0].get('payment_proof_ids')).toBe('proof-a,proof-b')
    expect(calls.confirms[0].get('interview_round')).toBe('L2')
  })

  it('books on the verified payment when it covers the booking', async () => {
    const calls = stubFetch({ uploads: [verifiedUpload(5000, { complete: true })] })
    await fillRoundWise(/payment verified/i)

    fireEvent.click(screen.getByRole('button', { name: /confirm booking/i }))
    await waitFor(() => expect(calls.confirms).toHaveLength(1))
    expect(calls.confirms[0].get('payment_proof_ids')).toBe('proof-a')
    expect(screen.queryByText('Attach the payment screenshot.')).toBeNull()
  })

  it('a confirmation the server finds short says so, and reopens the upload', async () => {
    const calls = stubFetch({
      uploads: [verifiedUpload(2000, { complete: true })],
      confirmFailure: {
        status: 'error', payment_due: true, payment_reason: 'verified_payment_short',
        balance_due: 3000, verified_total: 2000, amount_due: 5000,
        message: 'The verified payments add up to Rs 2,000, below the Rs 5,000 minimum charge. Upload the remaining payment screenshot(s) before confirming.',
      },
    })
    await fillRoundWise(/payment verified/i)
    expect(paymentInput()).toBeUndefined()

    fireEvent.click(screen.getByRole('button', { name: /confirm booking/i }))
    await waitFor(() => expect(calls.confirms).toHaveLength(1))

    expect(await screen.findByText(SHORT)).toBeTruthy()
    expect(screen.queryByText('Upload and verify the payment screenshot to continue.')).toBeNull()
    expect(paymentInput()).toBeTruthy()
    expectNoPricing()
  })

  it('with no screenshot at all, still asks for one', async () => {
    stubFetch({ uploads: [] })
    render(<SubmitSlotPage />)
    fireEvent.click(await screen.findByRole('button', { name: /profile service/i }))
    fireEvent.click(await screen.findByText('Round-wise'))
    fireEvent.change(screen.getByPlaceholderText(/type client name/i), { target: { value: 'Test Candidate' } })
    fireEvent.change(screen.getByPlaceholderText(/10-digit phone number/i), { target: { value: '9000000101' } })
    fireEvent.change(screen.getByPlaceholderText(/choose or type the designation/i), { target: { value: 'Java' } })
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'L2' } })
    attach(inviteInput(), [screenshot('invite')])
    await waitFor(() => expect(document.querySelector('.ai-node-progress--active')).toBeNull())

    fireEvent.click(screen.getByRole('button', { name: /confirm booking/i }))
    expect(await screen.findByText('Attach the payment screenshot.')).toBeTruthy()
    expect(screen.queryByText(SHORT)).toBeNull()
  })
})
