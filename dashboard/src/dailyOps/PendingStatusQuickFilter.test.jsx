/**
 * Daily Ops: the Pending Status quick filter beside Today (11 Dec 2026).
 *
 * Production, 11 Dec: 14 interviews had ended with no status recorded and
 * Daily Ops listed none of them. The opening Upcoming view drops a sitting the
 * hour it ends, and nothing else on the page reached it unless someone picked
 * its exact date.
 *
 * The page opens on two sections at once (owner, 11 Dec): Pending Status --
 * every ended interview still waiting for a status, whatever its date -- and
 * Upcoming straight under it. Pending Status is also Today's twin: the same
 * button, beside it, with its live count; a click narrows the page to the
 * ended ones and a second brings both sections back. It and Today are never
 * on together. Recording a status takes the interview off the list and the
 * count at once. On a desktop (wider
 * than 1100px) search, every filter and the actions share one row; narrower
 * screens keep the filters behind Filters and sort. Names are invented.
 */
import React from 'react'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../context/AuthContext.jsx', () => ({
  useAuth: () => ({ role: 'admin', reference: '', enabled: false }),
}))
vi.mock('../context/ConfirmContext.jsx', () => ({
  useConfirm: () => ({ confirm: vi.fn(async () => true) }),
}))

import { DailyOpsPanel } from './DailyOpsPanel.jsx'
import { openRowEdit, setAttendance, setNote } from './rowEditTestHelpers.js'
import { captureLayout } from '../test/captureLayout.js'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const CSS = readFileSync(join(dirname(fileURLToPath(import.meta.url)), '..', 'dailyOps.css'), 'utf-8')

// 11:30 IST on 11 December.
const NOW = '2026-12-11T06:00:00Z'
const TODAY = '2026-12-11'

const row = (name, date, time = '10:00', time_end = '11:00') => ({
  id: name.split(' ')[0].toLowerCase(),
  name, phone: '9000000001', date, time, time_end,
  technology: 'Python', interview_round: 'L1', interview_attendee: 'Beluna',
  interview_attendance_status: '',
})

// Ended with no status: a year back, last week, yesterday, and this morning.
const ENDED = [
  row('Asha Fakename', '2025-11-06'),
  row('Bala Fakename', '2026-12-08'),
  row('Chitra Fakename', '2026-12-10'),
  row('Dev Fakename', TODAY, '09:00', '10:00'),
]
// Still to come: this afternoon, and further off than the old 30-day window.
const UPCOMING = [
  row('Esha Fakename', TODAY, '15:00', '16:00'),
  row('Farah Fakename', '2027-03-01'),
]

let calls
let store
const unresolved = list => list.filter(r => !store[r.id])

function reply(body) {
  return { ok: true, status: 200, headers: { get: () => 'application/json' }, json: async () => body }
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  vi.setSystemTime(new Date(NOW))
  calls = []
  store = {}
  vi.stubGlobal('fetch', vi.fn(async (input, init = {}) => {
    const url = new URL(String(input), 'http://localhost')
    const method = (init.method || 'GET').toUpperCase()
    calls.push({ url, method })
    const saved = url.pathname.match(/\/candidates\/([^/]+)\/interview-attendance$/)
    if (saved && method !== 'GET') {
      store[saved[1]] = JSON.parse(init.body || '{}').status || 'cancelled'
      return reply({ status: 'ok' })
    }
    const ended = unresolved(ENDED)
    if (url.pathname.endsWith('/interviews/global')) {
      return reply({
        status: 'ok',
        interviews: {},
        awaiting_status_count: ended.length,
        booking_overview: { total: 0, by_candidate: [], by_level: [], by_technology: [] },
      })
    }
    if (url.pathname.endsWith('/interviews/monitor')) {
      if (url.searchParams.get('pending_status') === 'true') {
        return reply({ status: 'ok', interviews: ended, count: ended.length, awaiting_count: ended.length })
      }
      const upcoming = unresolved(UPCOMING)
      return reply({ status: 'ok', interviews: upcoming, count: upcoming.length, awaiting_count: ended.length })
    }
    if (url.pathname.endsWith('/interviews/daily')) {
      const day = [...ENDED, ...UPCOMING].filter(r => r.date === url.searchParams.get('date'))
      return reply({ status: 'ok', interviews: day, count: day.length })
    }
    return reply({ status: 'ok' })
  }))
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const pendingButton = () => screen.getByRole('button', { name: /^Pending Status/ })
const todayButton = () => screen.getByRole('button', { name: 'Today' })
const dateTrigger = () => screen.getByRole('button', { name: /^Filter interviews by date/ })
const rosterCalls = () => calls.filter(c => /\/interviews\/(daily|monitor)$/.test(c.url.pathname)).map(c => c.url)
const lastRosterCall = () => rosterCalls().at(-1)
const lastGlobalCall = () => calls.filter(c => c.url.pathname.endsWith('/interviews/global')).map(c => c.url).at(-1)
const shown = () => [...document.querySelectorAll('tbody tr')]
  .map(tr => [...ENDED, ...UPCOMING].find(r => tr.textContent.includes(r.name))?.name.split(' ')[0])
  .filter(Boolean)
  .sort()

/** For the layout harness: the controls live in Filters and sort, opened. */
function captureOpen(name) {
  const disclosure = document.querySelector('details.ui-filter-disclosure')
  if (disclosure) disclosure.open = true
  captureLayout(name)
}

async function renderPanel() {
  render(<DailyOpsPanel />)
  await waitFor(() => expect(lastRosterCall()).toBeTruthy())
  await waitFor(() => expect(pendingButton()).toHaveTextContent('Pending Status (4)'))
}

/** A screen as wide as `width`, for the page's media queries. */
function screenWidth(width) {
  vi.stubGlobal('matchMedia', query => {
    const min = query.match(/min-width:\s*(\d+)px/)
    const max = query.match(/max-width:\s*(\d+)px/)
    const matches = (!min || width >= Number(min[1])) && (!max || width <= Number(max[1]))
    return { matches, media: query, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} }
  })
}

const names = section => [...document.querySelectorAll(`.ops-roster-section--${section} tr.ops-interview-row`)]
  .map(tr => [...ENDED, ...UPCOMING].find(r => tr.textContent.includes(r.name))?.name.split(' ')[0])
  .filter(Boolean)

/** Pending Status alone: the button lit, one read, only the ended ones. */
async function expectPendingStatus() {
  await waitFor(() => expect(lastRosterCall().searchParams.get('pending_status')).toBe('true'))
  expect(lastRosterCall().searchParams.has('upcoming_only')).toBe(false)
  await waitFor(() => expect(shown()).toEqual(['Asha', 'Bala', 'Chitra', 'Dev']))
  expect(document.querySelector('.ops-roster-section--upcoming')).toBeNull()
  expect(pendingButton()).toHaveAttribute('aria-pressed', 'true')
  expect(pendingButton().className).toContain('ops-roster-today--active')
  expect(todayButton()).toHaveAttribute('aria-pressed', 'false')
}

/** How the page opens: Pending Status, then Upcoming, read together. */
async function expectBothSections(ended = ['Asha', 'Bala', 'Chitra', 'Dev']) {
  await waitFor(() => expect(lastRosterCall().searchParams.get('upcoming_only')).toBe('true'))
  const [pending, upcoming] = rosterCalls().slice(-2)
  expect(pending.searchParams.get('pending_status')).toBe('true')
  expect(upcoming.searchParams.has('pending_status')).toBe(false)
  await waitFor(() => expect(names('ended').sort()).toEqual(ended))
  // Latest to oldest, the Sort default (20 Dec 2026): 1 Mar 2027, then today.
  expect(names('upcoming')).toEqual(['Farah', 'Esha'])
  const sections = [...document.querySelectorAll('tbody.ops-roster-section')].map(node => node.className.match(/--(\w+)/)[1])
  expect(sections).toEqual(['ended', 'upcoming'])
  // On a phone the button is in the Filters and sort sheet, closed.
  const button = screen.queryByRole('button', { name: /^Pending Status/ })
  if (button) expect(button).toHaveAttribute('aria-pressed', 'false')
}

async function narrowToPendingStatus() {
  fireEvent.click(pendingButton())
  await expectPendingStatus()
}

describe('the Pending Status button', () => {
  it('is not needed to see either section: the page opens on Pending Status and Upcoming together', async () => {
    await renderPanel()
    await expectBothSections()
    const url = lastRosterCall()
    expect(url.pathname).toMatch(/\/interviews\/monitor$/)
    expect(lastGlobalCall().searchParams.get('upcoming_only')).toBe('true')
    // The count says what the Pending Status section holds.
    expect(pendingButton()).toHaveTextContent(`Pending Status (${names('ended').length})`)
    const head = document.querySelector('.ops-roster-section--ended .ops-roster-section-head')
    expect(head.querySelector('.ops-roster-section-title')).toHaveTextContent('Pending Status')
    expect(head.querySelector('.ops-roster-section-count')).toHaveTextContent('4')
    const upcomingHead = document.querySelector('.ops-roster-section--upcoming .ops-roster-section-head')
    expect(upcomingHead.querySelector('.ops-roster-section-title')).toHaveTextContent('Upcoming interviews')
    expect(upcomingHead.querySelector('.ops-roster-section-count')).toHaveTextContent('2')
    // Nothing to reset: this is how the page opens.
    expect(screen.getByRole('button', { name: /Reset Filters/ })).toBeDisabled()
    captureOpen('daily-ops-pending-status-off')
  })

  it('sits beside Today as the same button, with no Show/Hide pair', async () => {
    await renderPanel()
    expect(todayButton().nextElementSibling).toBe(pendingButton())
    expect(pendingButton().className.replace(' ops-roster-today--active', '').replace(' ops-roster-today--waiting', ''))
      .toBe(todayButton().className.replace('ops-roster-today', 'ops-roster-today ops-roster-today--pending'))
    expect(screen.queryByRole('button', { name: /Show Pending|Hide Pending/ })).toBeNull()
  })

  it('narrows the page to the ended ones on a click, and brings both sections back on a second', async () => {
    await renderPanel()
    await expectBothSections()
    await narrowToPendingStatus()
    expect(dateTrigger()).toHaveTextContent('Any date')
    expect(lastGlobalCall().searchParams.get('pending_status')).toBe('true')
    expect(pendingButton()).toHaveTextContent('Pending Status (4)')
    expect(document.querySelector('.ops-roster-section--ended').textContent).toContain('Ended — awaiting status update')
    captureOpen('daily-ops-pending-status-on')
    fireEvent.click(pendingButton())
    await expectBothSections()
  })

  it('and Today are never on together', async () => {
    await renderPanel()
    await expectBothSections()

    fireEvent.click(todayButton())
    await waitFor(() => expect(lastRosterCall().searchParams.get('date')).toBe(TODAY))
    expect(todayButton()).toHaveAttribute('aria-pressed', 'true')
    expect(pendingButton()).toHaveAttribute('aria-pressed', 'false')
    expect(pendingButton()).toHaveTextContent('Pending Status (4)')

    fireEvent.click(pendingButton())
    await expectPendingStatus()
  })

  it('is turned off by a date or period from the calendar, and Reset brings both sections back', async () => {
    await renderPanel()
    await expectBothSections()
    fireEvent.click(dateTrigger())
    const calendar = screen.getByRole('dialog', { name: 'Choose a date' })
    fireEvent.click(within(calendar).getByRole('button', { name: 'This Week' }))
    await waitFor(() => expect(lastRosterCall().searchParams.get('from')).toBe('2026-12-07'))
    expect(pendingButton()).toHaveAttribute('aria-pressed', 'false')

    fireEvent.click(screen.getByRole('button', { name: /Reset Filters \(1 set\)/ }))
    await expectBothSections()

    await narrowToPendingStatus()
    fireEvent.click(screen.getByRole('button', { name: /Reset Filters \(1 set\)/ }))
    await expectBothSections()
  })

  it('drops an interview from the list and the count the moment its status is saved', async () => {
    await renderPanel()
    await expectBothSections()

    openRowEdit('Bala Fakename')
    const form = await waitFor(() => {
      const node = document.querySelector('form.ops-slot-modal')
      if (!node) throw new Error('the Edit dialog did not open')
      return node
    })
    setAttendance('cancelled')
    setNote('Candidate cancelled.')
    await act(async () => { fireEvent.submit(form) })

    await waitFor(() => expect(calls.some(c => c.method === 'POST' && c.url.pathname.endsWith('/bala/interview-attendance'))).toBe(true))
    await waitFor(() => expect(names('ended').sort()).toEqual(['Asha', 'Chitra', 'Dev']))
    expect(pendingButton()).toHaveTextContent('Pending Status (3)')
    expect(document.querySelector('.ops-roster-section--ended .ops-roster-section-count')).toHaveTextContent('3')
    // And a re-read agrees: it does not come back, and Upcoming stays.
    fireEvent.click(screen.getByRole('button', { name: /^Refresh$/ }))
    await waitFor(() => expect(rosterCalls().length).toBeGreaterThan(4))
    await act(async () => { await Promise.resolve() })
    await expectBothSections(['Asha', 'Chitra', 'Dev'])
    expect(pendingButton()).toHaveTextContent('Pending Status (3)')
  })
})

describe('the controls row', () => {
  it('on a desktop holds search, every filter and the actions in one row, nothing behind a disclosure', async () => {
    screenWidth(1440)
    await renderPanel()
    const row = document.querySelector('.ops-roster-controls__filters')
    expect(row.querySelector('details')).toBeNull()
    expect(screen.queryByText('Filters and sort')).toBeNull()
    const order = [...row.querySelectorAll('.ops-roster-search, .ops-roster-control--date, .ops-roster-today, .ops-roster-controls__actions')]
      .map(node => node.className.split(' ').find(name => name.startsWith('ops-roster-')))
    expect(order).toEqual(['ops-roster-search', 'ops-roster-control', 'ops-roster-today', 'ops-roster-today', 'ops-roster-controls__actions'])
    // Every one of them a child of the row itself, laid out as one flex line.
    for (const node of [row.querySelector('.ops-roster-search'), pendingButton(), row.querySelector('.ops-roster-controls__actions')]) {
      expect(node.parentElement).toBe(row)
    }
    captureLayout('daily-ops-desktop-row')
  })

  it('gives the search box the short placeholder where the desktop row is tight', async () => {
    // The screen-width starting point; on the page the box then shows the
    // longest that fits the room it has (DailyOpsFullWidth.test.jsx).
    screenWidth(1180)
    await renderPanel()
    expect(screen.getByLabelText('Candidate search').getAttribute('placeholder')).toBe('Search')
    cleanup()
    screenWidth(1280)
    await renderPanel()
    expect(screen.getByLabelText('Candidate search').getAttribute('placeholder')).toBe('Search name or phone')
    cleanup()
    screenWidth(1440)
    await renderPanel()
    expect(screen.getByLabelText('Candidate search').getAttribute('placeholder')).toBe('Search candidate or phone...')
  })

  it('keeps Refresh and Reset named when the row shows only their icons', async () => {
    screenWidth(1280)
    await renderPanel()
    const refresh = screen.getByRole('button', { name: 'Refresh' })
    expect(refresh.getAttribute('title')).toMatch(/^Refresh\. Updated .+ IST$/)
    expect(screen.getByRole('button', { name: /^Reset Filters/ })).toBeTruthy()
  })

  it('on a phone puts the view, its count, Refresh and Filters and sort in the list\'s title bar', async () => {
    screenWidth(390)
    render(<DailyOpsPanel />)
    await waitFor(() => expect(lastRosterCall()).toBeTruthy())
    // Both sections from the first paint, as on a desktop.
    await expectBothSections()
    // The 11 Dec 2026 mobile design: no controls row, a title bar instead.
    expect(document.querySelector('.daily-ops-page .ops-roster-controls')).toBeNull()
    const bar = document.querySelector('.m-section-bar')
    await waitFor(() => expect(bar.querySelector('.m-section-bar__title')).toHaveTextContent('Pending & upcoming(6)'))
    expect(within(bar).getByRole('button', { name: 'Refresh' })).toBeTruthy()
    // No "Updated hh:mm" line under the title (16 Dec 2026): Refresh's tooltip has it.
    expect(bar.textContent).not.toMatch(/Updated/)
    // Both sections are how the page opens, so no filter is counted yet.
    expect(within(bar).getByRole('button', { name: 'Filters and sort' })).toHaveAttribute('aria-expanded', 'false')
    // Pending Status and Today are in the sheet, the same buttons as on a desktop.
    fireEvent.click(within(bar).getByRole('button', { name: 'Filters and sort' }))
    const sheet = screen.getByRole('dialog', { name: 'Filters and sort' })
    expect(within(sheet).getByRole('button', { name: /^Pending Status/ })).toHaveTextContent('Pending Status (4)')
    fireEvent.click(within(sheet).getByRole('button', { name: /^Pending Status/ }))
    await expectPendingStatus()
    expect(bar.querySelector('.m-section-bar__title-text')).toHaveTextContent('Pending status')
    expect(screen.getByRole('button', { name: 'Filters and sort, 1 in use' })).toBeTruthy()
    expect(within(sheet).getByRole('button', { name: 'Apply (1)' })).toBeTruthy()
    // The views menu goes straight back.
    fireEvent.click(within(bar).getByRole('button', { name: 'Views' }))
    fireEvent.click(screen.getByRole('menuitemcheckbox', { name: 'Pending & upcoming' }))
    await expectBothSections()
    captureLayout('daily-ops-phone-title-bar')
  })

  it('keeps the filters behind Filters and sort on a tablet or phone', async () => {
    screenWidth(1024)
    await renderPanel()
    const disclosure = document.querySelector('.ops-roster-controls__filters details.ui-filter-disclosure')
    expect(disclosure).not.toBeNull()
    expect(disclosure.contains(pendingButton())).toBe(true)
  })
})

describe('the live count', () => {
  it('stands out on the button: bold, and amber while the button is off', async () => {
    await renderPanel()
    await expectBothSections()
    const count = pendingButton().querySelector('.ops-roster-today__count')
    expect(count.textContent).toBe('(4)')
    expect(pendingButton().className).toContain('ops-roster-today--waiting')
    await narrowToPendingStatus()
    expect(pendingButton().querySelector('.ops-roster-today__count').textContent).toBe('(4)')
    expect(pendingButton().className).toContain('ops-roster-today--waiting')
    expect(CSS).toContain('.ops-roster-today--waiting:not(.ops-roster-today--active) .ops-roster-today__count { color: #fbbf24; }')
  })
})

describe('the sidebar badge', () => {
  it('hears every unresolved interview from the opening view: still to come plus ended', async () => {
    const seen = []
    const listener = event => seen.push(event.detail?.pendingCount)
    window.addEventListener('teleautomation:pending-work-changed', listener)
    try {
      await renderPanel()
      await expectBothSections()
      await waitFor(() => expect(seen).toContain(UPCOMING.length + ENDED.length))
      // Pending Status alone holds only part of them, so it asks the badge to re-read.
      seen.length = 0
      await narrowToPendingStatus()
      await waitFor(() => expect(seen.length).toBeGreaterThan(0))
      expect(seen.every(count => count === undefined)).toBe(true)
    } finally {
      window.removeEventListener('teleautomation:pending-work-changed', listener)
    }
  })
})
