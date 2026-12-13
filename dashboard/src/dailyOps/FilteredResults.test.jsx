/**
 * Daily Ops: what the list says about a filtered result (owner, 14 Dec 2026).
 *
 * Two things were wrong at every width:
 *  - a finished read that the filters left empty -- a status tab with nothing
 *    in it on a dated view, above all -- drew a blank list with no message,
 *    and a failed read was announced as a day with no interviews;
 *  - the phone list's title counted every row before the Status tab narrowed
 *    them, so "Today's interviews (14)" sat over an empty list.
 *
 * The status counters keep their own meaning: they count the rows before the
 * Status tab narrows them, and are checked here not to move. Names invented.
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
import { countStatusRows } from './interviewStatuses.js'

const TODAY = '2026-10-06'
const PEOPLE = [
  ['Asha Testname', '', 'L1'], ['Bala Testname', '', 'L2'],
  ['Chitra Testname', 'attended', 'L1'], ['Dev Testname', 'attended', 'L2'], ['Esha Testname', 'attended', 'L1'],
  ['Farid Testname', 'not_attended', 'L1'], ['Gita Testname', 'technical_issue', 'L2'],
  ['Hari Testname', 'rescheduled', 'L1'], ['Indu Testname', 'released_for_reschedule', 'L2'],
  ['Jai Testname', 're_service', 'L1'],
]
const ROWS = PEOPLE.map(([name, status, round], i) => ({
  id: `r${i}`, name, phone: `90000008${String(i).padStart(2, '0')}`, date: TODAY,
  time: `${String(9 + i).padStart(2, '0')}:00`, time_end: `${String(9 + i).padStart(2, '0')}:30`,
  technology: 'Java', interview_round: round, interview_attendee: 'Bhavana',
  interview_attendance_status: status,
}))

function jsonResponse(body, status = 200) {
  return { ok: status < 400, status, headers: { get: () => 'application/json' }, json: async () => body }
}

function setWidth(kind) {
  window.matchMedia = query => ({
    matches: kind === 'phone' ? query === '(max-width: 767px)' : kind === 'desktop' ? query === '(min-width: 1101px)' : false,
    media: query, addEventListener() {}, removeEventListener() {},
  })
}

let calls
let rosterFails
let holdRoster
beforeEach(() => {
  calls = []
  rosterFails = false
  holdRoster = null
  vi.useFakeTimers({ shouldAdvanceTime: true })
  vi.setSystemTime(new Date(`${TODAY}T03:00:00Z`))
  vi.stubGlobal('fetch', vi.fn(async (input) => {
    const url = new URL(String(input), 'http://localhost')
    calls.push(url)
    const rounds = url.searchParams.getAll('round')
    const search = (url.searchParams.get('search') || '').toLowerCase()
    const rows = ROWS.filter(r => (!rounds.length || rounds.includes(r.interview_round)) && (!search || r.name.toLowerCase().includes(search)))
    if (url.pathname.endsWith('/interviews/global')) {
      return jsonResponse({
        status: 'ok', available_months: [], awaiting_status_count: 0,
        interviews: { ...countStatusRows(rows, r => r.interview_attendance_status), by_candidate: [], by_technology: [] },
        booking_overview: { total: rows.length, by_candidate: [], by_level: [], by_technology: [] },
      })
    }
    if (/\/interviews\/(daily|monitor)$/.test(url.pathname)) {
      if (holdRoster) await holdRoster
      if (rosterFails) return jsonResponse({ status: 'error', message: 'Roster read failed (test)' }, 500)
      // Pending Status: the ended ones with no status, any date.
      const body = url.searchParams.get('pending_status') === 'true'
        ? rows.filter(r => !r.interview_attendance_status)
        : rows
      return jsonResponse({ status: 'ok', interviews: body, count: body.length, awaiting_interviews: [] })
    }
    return jsonResponse({ status: 'ok' })
  }))
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  delete window.matchMedia
})

const strip = () => document.querySelector('.ops-topbar__kpis')
const card = name => [...strip().querySelectorAll('.ops-dash-kpi')].find(c => c.querySelector('.ops-dash-kpi__label').textContent === name)
const cardCount = name => card(name).querySelector('.ops-dash-kpi__value').textContent
const shown = () => [...document.querySelectorAll('.ops-table-area tbody tr')]
  .map(tr => ROWS.find(r => tr.textContent.includes(r.name))?.name).filter(Boolean)
const emptyState = () => document.querySelector('.ops-table-area .ops-roster-empty')
const headingCount = () => document.querySelector('.m-section-bar__count')?.textContent ?? null
const sheet = () => screen.getByRole('dialog', { name: 'Filters and sort' })

async function renderPanel() {
  render(<DailyOpsPanel />)
  await waitFor(() => expect(strip()?.querySelectorAll('.ops-dash-kpi').length).toBeGreaterThan(0))
  await waitFor(() => expect(cardCount('Scheduled')).not.toBe('…'))
  await act(async () => { await Promise.resolve() })
}

async function tap(name) {
  await act(async () => { fireEvent.click(card(name)) })
  await act(async () => { await Promise.resolve() })
}

/** A counter tapped on the opening view opens Today's list narrowed to it. */
async function openTodayNarrowedTo(name) {
  await tap(name)
  await waitFor(() => expect(document.querySelector('.ops-topbar__scope').textContent).toMatch(/Today/))
}

async function chooseRound(round) {
  // The menu stays open between ticks; open it only if it is closed.
  if (!screen.queryByRole('group', { name: 'Interview rounds' })) fireEvent.click(within(sheet()).getByRole('button', { name: /^Profile \+ Round/ }))
  fireEvent.click(within(screen.getByRole('group', { name: 'Interview rounds' })).getByRole('checkbox', { name: new RegExp(`^${round}\\b`) }))
}

describe('a filtered read with nothing in it says so', () => {
  for (const kind of ['phone', 'tablet', 'desktop']) {
    it(`on a dated view with a status that has no interviews (${kind})`, async () => {
      setWidth(kind)
      await renderPanel()
      await openTodayNarrowedTo('Cancelled')
      await waitFor(() => expect(emptyState()).not.toBeNull())
      expect(shown()).toEqual([])
      expect(emptyState().querySelector('strong').textContent).toBe('No interviews found')
      // It names what narrowed it, and where it looked.
      expect(emptyState().textContent).toMatch(/Nothing matches interview status Cancelled on .*6 Oct/)
      expect(emptyState().getAttribute('role')).toBe('status')
    })
  }

  it('when the server returns nothing for a round and a search', async () => {
    setWidth('desktop')
    await renderPanel()
    fireEvent.click(screen.getByRole('button', { name: /^Today$/ }))
    await waitFor(() => expect(shown()).toHaveLength(ROWS.length))
    fireEvent.change(screen.getByRole('textbox', { name: 'Candidate search' }), { target: { value: 'nobody' } })
    await waitFor(() => expect(calls.some(url => url.searchParams.get('search') === 'nobody')).toBe(true))
    await waitFor(() => expect(emptyState()).not.toBeNull())
    expect(emptyState().querySelector('strong').textContent).toBe('No interviews found')
    expect(emptyState().textContent).toContain('search "nobody"')
  })

  it('with a status and a round that do not meet, then rows again when the round is taken off', async () => {
    setWidth('phone')
    await renderPanel()
    await openTodayNarrowedTo('Technical issue')
    await waitFor(() => expect(shown()).toEqual(['Gita Testname']))
    fireEvent.click(screen.getByRole('button', { name: /^Filters and sort/ }))
    await chooseRound('L1')
    await waitFor(() => expect(emptyState()).not.toBeNull())
    expect(emptyState().textContent).toMatch(/round L1 · interview status Technical issue/)
    await chooseRound('L1')
    await waitFor(() => expect(shown()).toEqual(['Gita Testname']))
    expect(emptyState()).toBeNull()
  })

  it('in Pending Status, instead of claiming every status is recorded', async () => {
    setWidth('desktop')
    await renderPanel()
    fireEvent.click(screen.getByRole('button', { name: /^Pending Status/ }))
    await waitFor(() => expect(shown().sort()).toEqual(['Asha Testname', 'Bala Testname']))
    await tap('Attended')
    await waitFor(() => expect(emptyState()).not.toBeNull())
    expect(emptyState().querySelector('strong').textContent).toBe('No interviews found')
    expect(document.querySelector('.ops-table-area').textContent).not.toContain('Every ended interview has its status recorded.')
  })

  it('keeps the unfiltered empty day as it was: the day is named, not "found"', async () => {
    setWidth('desktop')
    await renderPanel()
    await act(async () => { rosterFails = false })
    // Nothing on the day at all, no filter.
    vi.mocked(fetch).mockImplementation(async (input) => {
      const url = new URL(String(input), 'http://localhost')
      if (/\/interviews\/(daily|monitor)$/.test(url.pathname)) return jsonResponse({ status: 'ok', interviews: [], count: 0, awaiting_interviews: [] })
      return jsonResponse({ status: 'ok', interviews: {}, available_months: [], booking_overview: { total: 0, by_candidate: [], by_level: [], by_technology: [] } })
    })
    fireEvent.click(screen.getByRole('button', { name: /^Today$/ }))
    await waitFor(() => expect(emptyState()).not.toBeNull())
    expect(emptyState().querySelector('strong').textContent).toMatch(/^No interviews on .*6 Oct/)
  })
})

describe('loading and failure are not "nothing found"', () => {
  it('says it is loading while a filtered read is out, even with rows from the last one', async () => {
    setWidth('phone')
    await renderPanel()
    await openTodayNarrowedTo('Cancelled')
    await waitFor(() => expect(emptyState()).not.toBeNull())
    let release
    holdRoster = new Promise(resolve => { release = resolve })
    fireEvent.click(screen.getByRole('button', { name: /^Filters and sort/ }))
    await chooseRound('L2')
    await waitFor(() => expect(document.querySelector('.ops-table-area').textContent).toContain('Loading interview roster…'))
    expect(emptyState()).toBeNull()
    // The title has no number to give until the read is in.
    expect(headingCount()).toBeNull()
    await act(async () => { release(); holdRoster = null })
    await waitFor(() => expect(emptyState()).not.toBeNull())
    expect(headingCount()).toBe('(0)')
  })

  it('reports a failed read as a failure, with no empty state and no count', async () => {
    setWidth('phone')
    rosterFails = true
    await renderPanel()
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('Roster read failed (test)'))
    expect(emptyState()).toBeNull()
    expect(document.querySelector('.ops-table-area').textContent).not.toMatch(/No interviews|No upcoming|up to date/)
    expect(headingCount()).toBeNull()
  })
})

describe('the phone list title counts what the list shows', () => {
  beforeEach(() => setWidth('phone'))

  it('follows the Status tab, down to zero, while the status counters keep their totals', async () => {
    await renderPanel()
    await waitFor(() => expect(headingCount()).toBe(`(${ROWS.length})`))
    await openTodayNarrowedTo('Attended')
    await waitFor(() => expect(shown()).toHaveLength(3))
    expect(headingCount()).toBe('(3)')
    // The counters still count the day before the Status tab narrows it.
    expect(cardCount('Scheduled')).toBe(String(ROWS.length))
    expect(cardCount('Attended')).toBe('3')
    expect(cardCount('Pending')).toBe('2')
    await tap('Cancelled')
    await waitFor(() => expect(shown()).toEqual([]))
    expect(headingCount()).toBe('(0)')
    expect(cardCount('Scheduled')).toBe(String(ROWS.length))
    await tap('Scheduled')
    await waitFor(() => expect(headingCount()).toBe(`(${ROWS.length})`))
  })

  it('counts the combination of status and round, and Reset brings the whole list back', async () => {
    await renderPanel()
    await openTodayNarrowedTo('Attended')
    fireEvent.click(screen.getByRole('button', { name: /^Filters and sort/ }))
    await chooseRound('L1')
    await waitFor(() => expect(shown().sort()).toEqual(['Chitra Testname', 'Esha Testname']))
    expect(headingCount()).toBe('(2)')
    fireEvent.keyDown(document, { key: 'Escape' })
    await act(async () => { fireEvent.click(within(sheet()).getByRole('button', { name: 'Reset' })) })
    await waitFor(() => expect(shown()).toHaveLength(ROWS.length))
    expect(headingCount()).toBe(`(${ROWS.length})`)
  })
})
