/**
 * Data Room -> Credentials: Reset Filters (6 Dec 2026, the owner's minimal
 * reproduction). Select Naukri (32), click Reset Filters: every credential
 * type is back and the list shows all 34, with Download counting the same 34.
 * Nothing is sent to the server: a reset only changes what is shown.
 */
import React from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../context/ConfirmContext.jsx', () => ({ useConfirm: () => ({ confirm: vi.fn() }) }))

import { DataRoomAccountsTab, SERVICE_FILTER_KEY } from './DataRoomAccountsTab.jsx'

// Invented people and addresses: 32 Naukri logins, one Gmail, one Telegram.
const ACCOUNTS = [
  ...Array.from({ length: 32 }, (_, i) => ({ id: `n${i}`, label: `Fake Person ${i} Naukri`, service: 'Naukri', username: `fake${i}@example.com`, has_password: true })),
  { id: 'gm', label: 'Ops mailbox', service: 'Gmail', username: 'ops@example.com', has_password: true },
  { id: 'tg', label: 'Telegram login number', service: 'Telegram', username: '+91 90000 00000', has_password: true },
]

let fetchMock
beforeEach(() => {
  window.sessionStorage.clear()
  fetchMock = vi.fn(async () => ({ ok: true, status: 200, json: async () => ({ status: 'ok' }) }))
  vi.stubGlobal('fetch', fetchMock)
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  window.sessionStorage.clear()
})

const type = () => screen.getByRole('combobox', { name: 'Credential type' })
const search = () => screen.getByRole('searchbox', { name: 'Search credentials' })
const shown = () => document.querySelectorAll('tbody .dr-acct-name').length
const download = () => screen.getByRole('button', { name: /^Download \(\d+\)/ })
const reset = () => screen.getByRole('button', { name: 'Reset Filters' })

describe('Reset Filters on Data Room credentials', () => {
  it('Naukri (32) -> Reset Filters -> all 34, and Download follows', () => {
    render(<DataRoomAccountsTab accounts={ACCOUNTS} onReload={() => {}} canExport />)
    expect(shown()).toBe(34)
    expect(reset()).toBeDisabled()

    fireEvent.change(type(), { target: { value: 'Naukri' } })
    expect(type().selectedOptions[0].textContent).toBe('Naukri (32)')
    expect(shown()).toBe(32)
    expect(download()).toHaveTextContent('Download (32)')
    expect(reset()).toBeEnabled()

    fireEvent.click(reset())
    expect(type().value).toBe('all')
    expect(type().selectedOptions[0].textContent).toBe('All Credentials (34)')
    expect(shown()).toBe(34)
    expect(download()).toHaveTextContent('Download (34)')
    expect(reset()).toBeDisabled()
    // The session's remembered type is All again, so it holds across the Data Room tabs.
    expect(window.sessionStorage.getItem(SERVICE_FILTER_KEY)).toBe('all')
    // A reset reads and writes nothing on the server.
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('clears a search together with the type', () => {
    render(<DataRoomAccountsTab accounts={ACCOUNTS} onReload={() => {}} canExport />)
    fireEvent.change(type(), { target: { value: 'Naukri' } })
    fireEvent.change(search(), { target: { value: 'Person 1' } })
    expect(shown()).toBeLessThan(32)
    fireEvent.click(reset())
    expect(search()).toHaveValue('')
    expect(shown()).toBe(34)
  })

  it('starts from a type remembered earlier in the session, and resets it too', () => {
    window.sessionStorage.setItem(SERVICE_FILTER_KEY, 'Naukri')
    render(<DataRoomAccountsTab accounts={ACCOUNTS} onReload={() => {}} />)
    expect(shown()).toBe(32)
    fireEvent.click(reset())
    expect(shown()).toBe(34)
  })
})
