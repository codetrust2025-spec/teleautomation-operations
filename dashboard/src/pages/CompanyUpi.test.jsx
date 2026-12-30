// @vitest-environment jsdom
import React from 'react'
import { afterEach, test, expect, vi } from 'vitest'
import { render, screen, fireEvent, cleanup, act } from '@testing-library/react'
import CompanyUpi from './CompanyUpi.jsx'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })
const uri = 'upi://pay?pa=example@upi&pn=Example'
async function display(data) {
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, json: async () => data })))
  await act(async () => { render(<CompanyUpi api="" />) })
}
test('only offers the approved receiver and never submits a booking', async () => {
  const writeText = vi.fn().mockResolvedValue(undefined)
  vi.stubGlobal('navigator', { clipboard: { writeText } })
  await display({ id: 'example@upi', name: 'Example', qr: 'data:image/png;base64,abcd', uri })
  fireEvent.click(screen.getByText('Pay by UPI'))
  expect(screen.getByText('Open UPI app').getAttribute('href')).toBe(uri)
  expect(screen.getByText('Copy UPI ID').type).toBe('button')
  fireEvent.click(screen.getByText('Copy UPI ID'))
  await screen.findByText('UPI ID copied')
  expect(writeText).toHaveBeenCalledWith('example@upi')
  expect(fetch).toHaveBeenCalledTimes(1)
})
test('no checkout when the receiver is unavailable', async () => {
  await display({})
  expect(screen.queryByText('Pay by UPI')).toBeNull()
})
