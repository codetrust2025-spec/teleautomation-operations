/**
 * NotificationAction: Daily Ops' header bell as one reusable component. Its
 * count is the shared unread mail count (notifications/mailUnread.js): the
 * summary read the sidebar badge uses, moved at once when Mail Alerts marks
 * an alert read or unread, and kept as it was when a read fails or is refused.
 */
import React from 'react'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../../notifications/mailEventStream.js', async (importOriginal) => ({
  ...(await importOriginal()),
  subscribeMailEvents: () => () => {},
}))

import { NotificationAction, NOTIFICATIONS_VIEW, notificationLabel } from './NotificationAction.jsx'
import { publishMailUnread } from '../../notifications/mailUnread.js'

let summary
beforeEach(() => {
  summary = { ok: true, body: { summary: { unread: 3 } } }
  vi.stubGlobal('fetch', vi.fn(async () => ({
    ok: summary.ok,
    status: summary.ok ? 200 : 403,
    json: async () => summary.body,
  })))
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const bell = () => screen.getByRole('button', { name: /^Mail Alerts/ })

describe('NotificationAction', () => {
  it('shows the unread count from the shared mail summary: a red dot, the number in its name', async () => {
    render(<NotificationAction />)
    await waitFor(() => expect(bell()).toHaveAccessibleName('Mail Alerts, 3 unread'))
    expect(bell()).toHaveClass('m-header-icon')
    expect(bell().querySelector('.m-header-icon__dot.m-header-icon__dot--alert')).not.toBeNull()
    expect(fetch).toHaveBeenCalledWith(expect.stringMatching(/\/api\/mail-monitoring\/summary$/), expect.objectContaining({ credentials: 'include' }))
  })

  it('moves at once when Mail Alerts marks alerts read or unread', async () => {
    render(<NotificationAction />)
    await waitFor(() => expect(bell()).toHaveAccessibleName('Mail Alerts, 3 unread'))
    act(() => { publishMailUnread(0) })
    expect(bell()).toHaveAccessibleName('Mail Alerts')
    expect(bell().querySelector('.m-header-icon__dot')).toBeNull()
    act(() => { publishMailUnread(1) })
    expect(bell()).toHaveAccessibleName('Mail Alerts, 1 unread')
  })

  it('keeps working when the summary is refused: no count, no error', async () => {
    summary = { ok: false, body: { detail: 'Not allowed' } }
    render(<NotificationAction />)
    await waitFor(() => expect(fetch).toHaveBeenCalled())
    expect(bell()).toHaveAccessibleName('Mail Alerts')
    expect(bell().querySelector('.m-header-icon__dot')).toBeNull()
  })

  it('opens Mail Alerts through the shell\'s navigation, or the opener it is given', async () => {
    const heard = vi.fn()
    window.addEventListener('teleautomation:navigate', heard)
    render(<NotificationAction />)
    fireEvent.click(bell())
    expect(heard).toHaveBeenCalledTimes(1)
    expect(heard.mock.calls[0][0].detail).toEqual({ view: NOTIFICATIONS_VIEW })
    window.removeEventListener('teleautomation:navigate', heard)

    cleanup()
    const onOpen = vi.fn()
    render(<NotificationAction onOpen={onOpen} />)
    fireEvent.click(bell())
    expect(onOpen).toHaveBeenCalledTimes(1)
  })

  it('marks itself while Mail Alerts is the page on screen', () => {
    render(<NotificationAction current />)
    expect(bell()).toHaveAttribute('aria-current', 'page')
    expect(bell()).toHaveClass('m-header-icon--current')
  })

  it('says the count in words', () => {
    expect(notificationLabel(0)).toBe('Mail Alerts')
    expect(notificationLabel(12)).toBe('Mail Alerts, 12 unread')
  })
})
