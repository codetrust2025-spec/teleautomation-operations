/**
 * Requests every page sent twice as it opened (Phase 2, F8, 12 Dec 2026).
 *
 * - /api/ai-recruitment/config: the mail event stream and the Gmail health
 *   check each read it at start-up, on every page. A read already on its way
 *   is now shared; once it is back, the next caller asks again.
 * - /public/slots/booked and /candidates/pending-works on Daily Ops: the
 *   roster's first read of a view announced itself as a change, so both were
 *   read again 40 ms after their own first read. A first read changes
 *   nothing; a real change (a status saved, a slot removed) still re-reads.
 */
import React from 'react'
import { act, cleanup, render, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { readAiRecruitmentConfig } from './aiRecruitmentConfig.js'
import { aiControlsRequest } from '../components/AiControlsDashboard.jsx'
import { useConfirmedSlotCount } from './slotBooking.js'
import { publishPendingWorkChanged } from '../dailyOps/PendingWorksProvider.jsx'

let resolvers
beforeEach(() => {
  resolvers = []
  vi.stubGlobal('fetch', vi.fn(() => new Promise(resolve => {
    resolvers.push(() => resolve({ ok: true, json: async () => ({ status: 'ok', enabled: true, slots: [] }) }))
  })))
})
afterEach(() => { cleanup(); vi.unstubAllGlobals() })

describe('the AI recruitment config', () => {
  it('is read once for callers that ask while it is on its way', async () => {
    const first = readAiRecruitmentConfig()
    const second = readAiRecruitmentConfig()
    expect(fetch).toHaveBeenCalledTimes(1)
    resolvers[0]()
    await expect(first).resolves.toEqual({ status: 'ok', enabled: true, slots: [] })
    await expect(second).resolves.toEqual({ status: 'ok', enabled: true, slots: [] })
  })

  it('is read again once that read is back, so it is never older than its request', async () => {
    const first = readAiRecruitmentConfig()
    resolvers[0]()
    await first
    const again = readAiRecruitmentConfig()
    expect(fetch).toHaveBeenCalledTimes(2)
    resolvers[1]()
    await again
  })

  it('resolves to nothing when it cannot be read', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, json: async () => ({}) })))
    await expect(readAiRecruitmentConfig()).resolves.toBeNull()
  })
  it('resolves to nothing on a network failure too', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch') }))
    await expect(readAiRecruitmentConfig()).resolves.toBeNull()
  })

  // Phase 3: AI Controls read it with its own request beside the startup read,
  // so opening the page sent two (measured on 12 Dec).
  it('is shared with AI Controls opening while the startup read is on its way', async () => {
    const startup = readAiRecruitmentConfig()
    const panel = aiControlsRequest('/api/ai-recruitment/config')
    expect(fetch).toHaveBeenCalledTimes(1)
    resolvers[0]()
    await expect(startup).resolves.toEqual({ status: 'ok', enabled: true, slots: [] })
    await expect(panel).resolves.toEqual({ status: 'ok', enabled: true, slots: [] })
  })

  it("still gives AI Controls the server's reason when it cannot be read", async () => {
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, status: 403, json: async () => ({ detail: 'Admin access required' }) })))
    const startup = readAiRecruitmentConfig()
    const panel = aiControlsRequest('/api/ai-recruitment/config')
    expect(fetch).toHaveBeenCalledTimes(1)
    await expect(panel).rejects.toThrow('Admin access required')
    await expect(startup).resolves.toBeNull()
  })

  it('never shares a save: a write to the config is its own request', async () => {
    const startup = readAiRecruitmentConfig()
    const save = aiControlsRequest('/api/ai-recruitment/config', { method: 'PUT', body: '{}' })
    expect(fetch).toHaveBeenCalledTimes(2)
    expect(fetch.mock.calls[1][1].method).toBe('PUT')
    resolvers.forEach(release => release())
    await Promise.all([startup, save])
  })
})

function SlotCount() {
  useConfirmedSlotCount()
  return null
}

describe("the roster's announcements", () => {
  it("do not re-read the confirmed slots for a view's first read, and do for a change", async () => {
    render(<SlotCount />)
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1))
    await act(async () => { resolvers[0]() })
    await act(async () => { publishPendingWorkChanged(3, { firstRead: true }) })
    expect(fetch).toHaveBeenCalledTimes(1)
    await act(async () => { publishPendingWorkChanged(2) })
    expect(fetch).toHaveBeenCalledTimes(2)
  })

  it('still give the sidebar badge the count a first read carries', () => {
    const seen = []
    const listen = event => seen.push(event.detail)
    window.addEventListener('teleautomation:pending-work-changed', listen)
    publishPendingWorkChanged(4, { firstRead: true })
    window.removeEventListener('teleautomation:pending-work-changed', listen)
    expect(seen).toEqual([{ pendingCount: 4, firstRead: true }])
  })
})
