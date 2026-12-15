import React from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

vi.mock('../context/ConfirmContext.jsx', () => ({ useConfirm: () => ({ confirm: vi.fn(async () => false) }) }))

import { DAYBREAK_WINDOW, OpenDaybreakAction } from './OpenDaybreakAction.jsx'
import { DataRoomDaybreakTab } from './DataRoomDaybreakTab.jsx'

let submitted
let opened
const popup = { closed: false, opener: 'operations', close: vi.fn(() => { popup.closed = true }) }

beforeEach(() => {
  submitted = []
  opened = []
  popup.closed = false
  popup.opener = 'operations'
  popup.close.mockClear()
  vi.spyOn(window, 'open').mockImplementation((url, name) => { opened.push({ url, name, at: fetch.mock?.calls?.length ?? 0 }); return popup })
  vi.spyOn(HTMLFormElement.prototype, 'submit').mockImplementation(function submit() {
    submitted.push({ method: this.method, action: this.action, target: this.target, fields: Object.fromEntries(new FormData(this)) })
  })
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

const respond = (status, body) => {
  globalThis.fetch = vi.fn(async () => ({ ok: status < 400, status, json: async () => body }))
}

describe('Open Daybreak', () => {
  it('is offered to the Operations administrator only', async () => {
    const view = { counts: {}, workers: [], accounts: [], daybreak_only: [], reconciliation: {}, remote_control: null, fetched_at: '2026-12-15T10:00:00Z' }
    respond(200, { status: 'ok', ...view })
    const { unmount } = render(<DataRoomDaybreakTab />)
    await screen.findByRole('heading', { name: 'Daybreak workers' })
    expect(screen.queryByRole('button', { name: 'Open Daybreak' })).toBeNull()
    unmount()
    render(<DataRoomDaybreakTab canOpenDaybreak />)
    expect(await screen.findByRole('button', { name: 'Open Daybreak' })).toBeInTheDocument()
  })

  it('opens the window inside the click, then posts the one-time code in a form body', async () => {
    respond(200, { status: 'ok', action: 'https://daybreak.example.test/sso/operations', code: 'one-time-code-abcdefghijklmnopqrstuvwxyz', expires_in: 60 })
    render(<OpenDaybreakAction />)
    fireEvent.click(screen.getByRole('button', { name: 'Open Daybreak' }))
    // Before any request: a window opened after an await would be blocked.
    expect(opened).toEqual([{ url: '', name: DAYBREAK_WINDOW, at: 0 }])
    await waitFor(() => expect(submitted).toHaveLength(1))
    expect(fetch).toHaveBeenCalledWith(expect.stringMatching(/\/api\/integrations\/daybreak\/sso\/start$/), { method: 'POST', credentials: 'include' })
    expect(submitted[0]).toEqual({
      method: 'post',
      action: 'https://daybreak.example.test/sso/operations',
      target: DAYBREAK_WINDOW,
      fields: { code: 'one-time-code-abcdefghijklmnopqrstuvwxyz' },
    })
    // The code is never put in a URL, and Daybreak gets no handle on this tab.
    expect(opened[0].url).toBe('')
    expect(popup.opener).toBeNull()
    expect(document.querySelector('form')).toBeNull()
  })

  it('closes the window and says so when Operations refuses', async () => {
    respond(403, { detail: 'Only the Operations administrator can open Daybreak from here.' })
    render(<OpenDaybreakAction />)
    fireEvent.click(screen.getByRole('button', { name: 'Open Daybreak' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Only the Operations administrator')
    expect(popup.close).toHaveBeenCalled()
    expect(submitted).toHaveLength(0)
  })

  it('never posts a code anywhere but an https address', async () => {
    respond(200, { status: 'ok', action: 'http://daybreak.example.test/sso/operations', code: 'one-time-code-abcdefghijklmnopqrstuvwxyz' })
    render(<OpenDaybreakAction />)
    fireEvent.click(screen.getByRole('button', { name: 'Open Daybreak' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Daybreak could not be opened')
    expect(submitted).toHaveLength(0)
  })
})
