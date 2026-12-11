/**
 * Book Interview Slot, Profile Service, signed out (11 Dec 2026): a profile's
 * balance is shown once the visitor gives a phone number on that profile.
 *
 * The server decides (tests/test_public_payment_privacy.py). Here the page:
 * asks for the number only when the server says so, sends it as verify_phone
 * (never as the booking's phone), shows the amount once it matches, says so
 * when it does not, shows the server's wait when it is limited, never prints
 * an amount it was not given -- and the profile line no longer says "Paid up"
 * for a profile that owes. A signed-in operator sees no new field. Names and
 * numbers are invented.
 */
import React from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { SubmitSlotPage } from './SubmitSlotPage.jsx'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const RAVI = { id: 'c-ravi', name: 'Ravi Testcase', technology: 'ServiceNow' }
const RIGHT = '9000000701'

function stub(paymentFor) {
  const asked = []
  const fetchMock = vi.fn(async (url, options) => {
    const target = String(url)
    const reply = (body, status = 200) => ({ ok: status < 400, status, headers: { get: () => 'application/json' }, json: async () => body })
    if (target.includes('/profile-payment?')) {
      const params = new URL(target, 'https://test.invalid').searchParams
      asked.push(params.get('verify_phone'))
      return reply(...paymentFor(params.get('verify_phone')))
    }
    if (target.endsWith('/booked')) return reply({ status: 'ok', slots: [] })
    if (target.includes('/public/slots/candidates')) return reply({ status: 'ok', candidates: [RAVI], payment_details: 'per_selection' })
    return reply({ status: 'ok' })
  })
  vi.stubGlobal('fetch', fetchMock)
  return asked
}

// The server compares numbers the way candidate_phone_identity normalises them.
const digits = phone => String(phone || '').replace(/\D/g, '').slice(-10)
const anonymous = phone => (
  digits(phone) === RIGHT
    ? [{ status: 'ok', balance_due: 5000, needs_payment_proof: true, payment_blocked: true, verified: true }]
    : phone
      ? [{ status: 'ok', verification_required: true, verification_failed: true }]
      : [{ status: 'ok', verification_required: true }]
)

async function choose() {
  render(<SubmitSlotPage />)
  const picker = await screen.findByRole('textbox', { name: 'Profile Service candidate' })
  fireEvent.focus(picker)
  fireEvent.click(screen.getByRole('option', { name: RAVI.name }))
}

const phoneBox = () => screen.findByRole('textbox', { name: /Your phone number/ })

it('asks a signed-out visitor for the phone and shows no amount until it matches', async () => {
  const asked = stub(anonymous)
  await choose()
  const box = await phoneBox()
  expect(screen.getByText('Enter the phone number on this profile to see its payment status.')).toBeInTheDocument()
  expect(document.body.textContent).not.toMatch(/₹/)
  expect(document.body.textContent).not.toMatch(/Paid up/)
  fireEvent.change(box, { target: { value: `+91 ${RIGHT}` } })
  expect((await screen.findAllByText('₹5,000')).length).toBeGreaterThan(0)
  expect(screen.getByText('₹5,000 due')).toBeInTheDocument()
  expect(asked).toEqual([null, `+91 ${RIGHT}`])
  // The field stays, saying the number matched, rather than vanishing.
  expect(screen.getByRole('textbox', { name: /Your phone number/ })).toHaveValue(`+91 ${RIGHT}`)
  expect(screen.getByText('✓ This phone number matches the profile.')).toBeInTheDocument()
})

it('hides the amount again when a matched number is changed to one that does not match', async () => {
  stub(anonymous)
  await choose()
  fireEvent.change(await phoneBox(), { target: { value: RIGHT } })
  expect(await screen.findByText('₹5,000 due')).toBeInTheDocument()
  fireEvent.change(screen.getByRole('textbox', { name: /Your phone number/ }), { target: { value: '9876543210' } })
  expect(await screen.findByText('This phone number does not match the selected profile.')).toBeInTheDocument()
  expect(document.body.textContent).not.toMatch(/₹/)
  expect(screen.getByRole('textbox', { name: /Your phone number/ })).toBeInTheDocument()
})

it('says when the number does not match, and keeps the amount hidden', async () => {
  stub(anonymous)
  await choose()
  fireEvent.change(await phoneBox(), { target: { value: '9876543210' } })
  expect(await screen.findByText('This phone number does not match the selected profile.')).toBeInTheDocument()
  expect(document.body.textContent).not.toMatch(/₹/)
})

it('does not ask before the number is whole', async () => {
  const asked = stub(anonymous)
  await choose()
  fireEvent.change(await phoneBox(), { target: { value: '90000' } })
  await new Promise(resolve => setTimeout(resolve, 700))
  expect(asked).toEqual([null])
})

it('shows the server’s wait when the check is limited', async () => {
  stub(phone => (phone ? [{ status: 'error', message: 'Too many attempts. Try again in 15 minutes.' }, 429] : [{ status: 'ok', verification_required: true }]))
  await choose()
  fireEvent.change(await phoneBox(), { target: { value: RIGHT } })
  expect(await screen.findByText('Too many attempts. Try again in 15 minutes.')).toBeInTheDocument()
})

it('a signed-in operator sees the payment straight away and no phone field', async () => {
  stub(() => [{ status: 'ok', balance_due: 5000, needs_payment_proof: false, payment_blocked: false }])
  await choose()
  expect(await screen.findByText('₹5,000 due')).toBeInTheDocument()
  expect(screen.queryByRole('textbox', { name: /Your phone number/ })).toBeNull()
})

it('a profile that owes nothing says Paid up from the payment answer', async () => {
  stub(() => [{ status: 'ok', balance_due: 0, needs_payment_proof: false, payment_blocked: false }])
  await choose()
  expect(await screen.findByText('Paid up')).toBeInTheDocument()
})

it('never prints ₹0 when the server withholds the amount', async () => {
  stub(() => [{ status: 'ok', needs_payment_proof: true, payment_blocked: true, balance_withheld: true }])
  await choose()
  expect(await screen.findByText(/A payment is pending on this profile/)).toBeInTheDocument()
  expect(document.body.textContent).not.toMatch(/₹0/)
  expect(document.body.textContent).not.toMatch(/Paid up/)
})
