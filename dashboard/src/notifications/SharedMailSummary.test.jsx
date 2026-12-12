/**
 * One mail summary read per moment, whoever asks (Phase 3, F8).
 *
 * The sidebar's Mail Alerts badge and its two submenu badges read the summary
 * as the shell opens, and again on every mail event. fetchMailSummary shares a
 * read already on its way only with callers asking about the same moment, and
 * each hook used to take "now" as that moment: the second hook, a millisecond
 * after the first, sent its own request. Measured on 12 Dec: two summary reads
 * on opening Mail Alerts, AI Controls, Candidates and Data Room.
 *
 * These drive the real hooks with a clock that moves between calls, as a real
 * one does.
 */
import React from 'react'
import { act, cleanup, render, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const subscribers = new Set()
vi.mock('./mailEventStream.js', () => ({
  subscribeMailEvents: (handler) => {
    subscribers.add(handler)
    return () => subscribers.delete(handler)
  },
}))

import { fetchMailSummary, useMailCategoryUnread, useMailUnreadCount } from './mailUnread.js'

function Badges() {
  const unread = useMailUnreadCount()
  const { selection, interview } = useMailCategoryUnread()
  return <span data-testid="counts">{`${unread}/${selection}/${interview}`}</span>
}

/** A clock that moves 1 ms every time anything reads it. */
function tickingClock(start = 1_000_000) {
  let now = start
  vi.spyOn(Date, 'now').mockImplementation(() => (now += 1))
  return { at: () => now }
}

/** fetch that answers only when told to, so reads overlap the way they do on a network. */
function heldFetch() {
  const pending = []
  vi.stubGlobal('fetch', vi.fn(() => new Promise(resolve => pending.push(resolve))))
  return {
    answer: (unread = 4) => {
      while (pending.length) pending.shift()({ ok: true, json: async () => ({ summary: { unread, selection_unread: 3, interview_unread: 1 } }) })
    },
  }
}

const summaryReads = () => fetch.mock.calls.filter(([url]) => String(url).endsWith('/api/mail-monitoring/summary')).length
const emit = (payload, meta) => subscribers.forEach(handler => handler(payload, meta))

beforeEach(() => subscribers.clear())
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks() })

describe('opening the shell', () => {
  it('reads the summary once for the sidebar badge and both submenu badges', async () => {
    tickingClock()
    const net = heldFetch()
    const view = render(<Badges />)
    expect(summaryReads()).toBe(1)
    await act(async () => net.answer(4))
    await waitFor(() => expect(view.getByTestId('counts').textContent).toBe('4/3/1'))
    expect(summaryReads()).toBe(1)
  })
})

describe('the live stream connecting', () => {
  it('takes every badge\'s counts from the greeting instead of reading again (Phase 4)', async () => {
    const clock = tickingClock()
    const net = heldFetch()
    const view = render(<Badges />)
    expect(summaryReads()).toBe(1)
    // The socket opens while the opening read is still out, as it did on Daily Ops.
    await act(async () => emit(
      { event: 'connected', summary: { unread: 7, selection_unread: 5, interview_unread: 2 } },
      { fromSocket: true, at: clock.at() },
    ))
    expect(summaryReads()).toBe(1)
    await waitFor(() => expect(view.getByTestId('counts').textContent).toBe('7/5/2'))
    await act(async () => net.answer(7))
  })

  it('still reads when a greeting comes without a summary', async () => {
    const clock = tickingClock()
    const net = heldFetch()
    render(<Badges />)
    await act(async () => net.answer(4))
    const before = summaryReads()
    await act(async () => emit({ event: 'connected' }, { fromSocket: true, at: clock.at() }))
    expect(summaryReads() - before).toBe(1)
    await act(async () => net.answer(4))
  })
})

describe('a mail event', () => {
  it('costs one read for every badge reacting to it', async () => {
    const clock = tickingClock()
    const net = heldFetch()
    render(<Badges />)
    await act(async () => net.answer(4))

    const before = summaryReads()
    await act(async () => emit({ event: 'notification_created' }, { fromSocket: true, at: clock.at() }))
    expect(summaryReads() - before).toBe(1)
    await act(async () => net.answer(5))
  })

  it('still sends a new read when the one on its way left before the event', async () => {
    tickingClock()
    const net = heldFetch()
    render(<Badges />)
    // The opening read is still out when a mail arrives: it cannot show that mail.
    const before = summaryReads()
    // emit stamps the arrival as it hands the event out, after that read left.
    await act(async () => emit({ event: 'notification_created' }, { fromSocket: true, at: Date.now() }))
    expect(summaryReads() - before).toBe(1)
    await act(async () => net.answer(6))
  })
})

describe('a read after a local change', () => {
  it('never takes a read that left before it, as before', async () => {
    tickingClock()
    heldFetch()
    fetchMailSummary({ since: 0 })
    const before = summaryReads()
    fetchMailSummary()
    expect(summaryReads()).toBe(before + 1)
  })
})
