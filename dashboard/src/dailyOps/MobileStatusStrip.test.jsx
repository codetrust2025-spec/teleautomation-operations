/**
 * Daily Ops on a phone: the status strip (owner, 14 Dec 2026).
 *
 * Phones used to show four status cards (Scheduled, Pending, Attended, Not
 * attended); the other five statuses were reachable only as chips in the
 * Filters and sort sheet, which also repeated the four. Now every status is a
 * card in one strip that scrolls sideways, in the desktop order and with the
 * desktop's behaviour, and the sheet no longer repeats them.
 *
 * These drive the real panel. jsdom performs no layout and applies no media
 * queries, so the swipe, the 44px targets and the absence of page overflow
 * are measured in Chrome and WebKit at 320-430px (see the PR); here the
 * stylesheet is read to hold the rules that make them, inside the phone
 * query. Names and numbers are invented.
 */
import React from 'react'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../context/AuthContext.jsx', () => ({
  useAuth: () => ({ role: 'admin', reference: '', enabled: false }),
}))
vi.mock('../context/ConfirmContext.jsx', () => ({
  useConfirm: () => ({ confirm: vi.fn(async () => true) }),
}))

import { DailyOpsPanel, revealActiveStatus, revealStatusCard } from './DailyOpsPanel.jsx'
import { OperatorPreferenceScope } from '../hooks/useOperatorPreference.js'
import { STATUS_TABS, countStatusRows } from './interviewStatuses.js'

const HERE = dirname(fileURLToPath(import.meta.url))
const MOBILE_CSS = readFileSync(join(HERE, '..', 'styles', 'mobile.css'), 'utf-8').replace(/\r\n/g, '\n')
const TODAY = '2026-10-06'

/** The nine, in the order the desktop shows them. */
const NINE = ['Scheduled', 'Pending', 'Attended', 'Not attended', 'Technical issue', 'Cancelled', 'Rescheduled', 'Awaiting new slot', 'Re-Service']

// Every status but Cancelled has someone, so one status is a zero-count card.
const PEOPLE = [
  ['Asha Testname', '', 'L1'], ['Bala Testname', '', 'L2'],
  ['Chitra Testname', 'attended', 'L1'], ['Dev Testname', 'attended', 'L2'], ['Esha Testname', 'attended', 'L1'],
  ['Farid Testname', 'not_attended', 'L1'],
  ['Gita Testname', 'technical_issue', 'L2'],
  ['Hari Testname', 'rescheduled', 'L1'],
  ['Indu Testname', 'released_for_reschedule', 'L2'],
  ['Jai Testname', 're_service', 'L1'],
]
const ROWS = PEOPLE.map(([name, status, round], i) => ({
  id: `r${i}`, name, phone: `90000007${String(i).padStart(2, '0')}`, date: TODAY,
  time: `${String(9 + i).padStart(2, '0')}:00`, time_end: `${String(9 + i).padStart(2, '0')}:30`,
  technology: 'Java', interview_round: round, interview_attendee: 'Bhavana',
  interview_attendance_status: status,
}))
const NAMES_BY_STATUS = {
  Scheduled: PEOPLE.map(p => p[0]),
  Pending: ['Asha Testname', 'Bala Testname'],
  Attended: ['Chitra Testname', 'Dev Testname', 'Esha Testname'],
  'Not attended': ['Farid Testname'],
  'Technical issue': ['Gita Testname'],
  Cancelled: [],
  Rescheduled: ['Hari Testname'],
  'Awaiting new slot': ['Indu Testname'],
  'Re-Service': ['Jai Testname'],
}

function jsonResponse(body) {
  return { ok: true, status: 200, headers: { get: () => 'application/json' }, json: async () => body }
}

function setWidth(kind) {
  window.matchMedia = query => ({
    matches: kind === 'phone' ? query === '(max-width: 767px)' : kind === 'desktop' ? query === '(min-width: 1101px)' : false,
    media: query, addEventListener() {}, removeEventListener() {},
  })
}

let calls
beforeEach(() => {
  calls = []
  vi.useFakeTimers({ shouldAdvanceTime: true })
  vi.setSystemTime(new Date(`${TODAY}T03:00:00Z`))
  vi.stubGlobal('fetch', vi.fn(async (input) => {
    const url = new URL(String(input), 'http://localhost')
    calls.push(url)
    const rounds = url.searchParams.getAll('round')
    const rows = ROWS.filter(r => !rounds.length || rounds.includes(r.interview_round))
    if (url.pathname.endsWith('/interviews/global')) {
      const counts = countStatusRows(rows, r => r.interview_attendance_status)
      return jsonResponse({
        status: 'ok', available_months: [], awaiting_status_count: 0,
        interviews: { ...counts, by_candidate: [], by_technology: [] },
        booking_overview: { total: rows.length, by_candidate: [], by_level: [], by_technology: [] },
      })
    }
    if (/\/interviews\/(daily|monitor)$/.test(url.pathname)) {
      return jsonResponse({ status: 'ok', interviews: rows, count: rows.length, awaiting_interviews: [] })
    }
    return jsonResponse({ status: 'ok' })
  }))
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  delete window.matchMedia
  window.localStorage.clear()
})

const strip = () => screen.getByRole('group', { name: /the list below|Today/ })
const cards = () => within(strip()).getAllByRole('button')
const label = card => card.querySelector('.ops-dash-kpi__label').textContent
const count = card => card.querySelector('.ops-dash-kpi__value').textContent
const card = name => cards().find(c => label(c) === name)
const pressed = () => cards().filter(c => c.getAttribute('aria-pressed') === 'true').map(label)
const shown = () => [...document.querySelectorAll('.ops-interview-table tbody tr')]
  .map(tr => ROWS.find(r => tr.textContent.includes(r.name))?.name).filter(Boolean)
const openSheet = () => fireEvent.click(screen.getByRole('button', { name: /^Filters and sort/ }))
const sheet = () => screen.getByRole('dialog', { name: 'Filters and sort' })

async function renderPanel(account = null) {
  render(account
    ? <OperatorPreferenceScope.Provider value={account}><DailyOpsPanel /></OperatorPreferenceScope.Provider>
    : <DailyOpsPanel />)
  await waitFor(() => expect(cards().length).toBeGreaterThan(0))
  await waitFor(() => expect(count(card('Scheduled'))).not.toBe('…'))
  await act(async () => { await Promise.resolve() })
}

async function tap(name) {
  await act(async () => { fireEvent.click(card(name)) })
  await act(async () => { await Promise.resolve() })
}

describe('on a phone, every status is a card in the strip', () => {
  beforeEach(() => setWidth('phone'))

  it('shows all nine, in the desktop order, with their live counts and zero ones too', async () => {
    await renderPanel()
    expect(cards().map(label)).toEqual(NINE)
    expect(cards().map(label)).toEqual(STATUS_TABS.map(tab => tab.label))
    expect(Object.fromEntries(cards().map(c => [label(c), count(c)]))).toEqual({
      Scheduled: '10', Pending: '2', Attended: '3', 'Not attended': '1', 'Technical issue': '1',
      Cancelled: '0', Rescheduled: '1', 'Awaiting new slot': '1', 'Re-Service': '1',
    })
    // Scheduled is the opening choice: every booked interview, no status filter.
    expect(pressed()).toEqual(['Scheduled'])
  })

  // A status with nothing in it (Cancelled here) empties the list; the card
  // still says 0. The table then shows no message of its own, at any width --
  // that is the roster's, unchanged here.
  it('applies each status at once, including one with nothing in it', async () => {
    await renderPanel()
    for (const name of NINE) {
      if (name === 'Scheduled') continue
      await tap(name)
      expect(pressed()).toEqual([name])
      await waitFor(() => expect(shown().sort()).toEqual([...NAMES_BY_STATUS[name]].sort()))
      // Each count stays the list it filters for.
      expect(count(card(name))).toBe(String(NAMES_BY_STATUS[name].length))
      // A second tap on the chosen card goes back to every status.
      await tap(name)
      expect(pressed()).toEqual(['Scheduled'])
    }
  })

  it('keeps Scheduled and Pending apart: Scheduled is every row, Pending only those with no status', async () => {
    await renderPanel()
    await tap('Pending')
    await waitFor(() => expect(shown().sort()).toEqual(NAMES_BY_STATUS.Pending))
    await tap('Scheduled')
    expect(pressed()).toEqual(['Scheduled'])
    await waitFor(() => expect(shown()).toHaveLength(ROWS.length))
    // Tapping Scheduled again is not a toggle: it stays chosen.
    await tap('Scheduled')
    expect(pressed()).toEqual(['Scheduled'])
  })

  it('is one labelled group of real buttons, each in the tab order and saying whether it is chosen', async () => {
    await renderPanel()
    expect(strip().getAttribute('aria-labelledby')).toBe('ops-kpi-scope')
    for (const c of cards()) {
      expect(c.tagName).toBe('BUTTON')
      expect(c.getAttribute('type')).toBe('button')
      expect(c.hasAttribute('tabindex')).toBe(false)
      expect(c.hasAttribute('aria-pressed')).toBe(true)
      expect(c.getAttribute('title')).toBeTruthy()
    }
    // Focus reaches the strip's own handler, which brings the card into view.
    const reveal = vi.spyOn(strip(), 'scrollWidth', 'get').mockReturnValue(0)
    fireEvent.focus(card('Re-Service'))
    expect(reveal).toHaveBeenCalled()
    reveal.mockRestore()
    // Keyboard: focus and Enter on a native button is a click.
    card('Re-Service').focus()
    expect(document.activeElement).toBe(card('Re-Service'))
    await tap('Re-Service')
    expect(pressed()).toEqual(['Re-Service'])
  })

  it('takes the statuses out of Filters and sort, and leaves everything else there', async () => {
    await renderPanel()
    openSheet()
    const inSheet = within(sheet())
    expect(inSheet.queryByRole('group', { name: 'Status' })).toBeNull()
    expect(sheet().querySelector('.m-chips')).toBeNull()
    for (const name of NINE.filter(n => n !== 'Pending')) {
      expect(inSheet.queryByRole('button', { name: new RegExp(`^${name}\\b`) })).toBeNull()
    }
    // The rest stays: the view, the date, Profile + Round, Filters (candidate,
    // attendee, sort), Today and Pending Status, and Reset / Apply.
    expect(inSheet.getByRole('button', { name: /^Profile \+ Round/ })).toBeTruthy()
    expect(inSheet.getByRole('button', { name: /^Today$/ })).toBeTruthy()
    expect(inSheet.getByRole('button', { name: /^Pending Status/ })).toBeTruthy()
    expect(sheet().querySelector('.ops-roster-control--date')).toBeTruthy()
    expect(sheet().querySelector('.ops-filter-trigger')).toBeTruthy()
    expect(inSheet.getByRole('button', { name: 'Reset' })).toBeTruthy()
    expect(inSheet.getByRole('button', { name: /^Apply/ })).toBeTruthy()
  })

  it('counts a status chosen in the strip as a filter in use, and the sheet\'s Reset puts it back', async () => {
    await renderPanel()
    await tap('Attended')
    await waitFor(() => expect(shown()).toHaveLength(3))
    expect(screen.getByRole('button', { name: /^Filters and sort, \d+ in use/ })).toBeTruthy()
    openSheet()
    await act(async () => { fireEvent.click(within(sheet()).getByRole('button', { name: 'Reset' })) })
    expect(pressed()).toEqual(['Scheduled'])
    await waitFor(() => expect(shown()).toHaveLength(ROWS.length))
  })

  it('combines a status with the sheet\'s other filters, and Reset clears both', async () => {
    await renderPanel()
    await tap('Attended')
    openSheet()
    fireEvent.click(within(sheet()).getByRole('button', { name: /^Profile \+ Round/ }))
    fireEvent.click(within(screen.getByRole('group', { name: 'Interview rounds' })).getByRole('checkbox', { name: /^L1\b/ }))
    await waitFor(() => expect(calls.some(url => url.searchParams.getAll('round').includes('L1'))).toBe(true))
    await waitFor(() => expect(shown().sort()).toEqual(['Chitra Testname', 'Esha Testname']))
    // The strip still says Attended, and its count follows the narrowed list.
    expect(pressed()).toEqual(['Attended'])
    await waitFor(() => expect(count(card('Attended'))).toBe('2'))
    // Escape closes the open menu; the sheet stays for its Reset.
    fireEvent.keyDown(document, { key: 'Escape' })
    await act(async () => { fireEvent.click(within(sheet()).getByRole('button', { name: 'Reset' })) })
    expect(pressed()).toEqual(['Scheduled'])
    await waitFor(() => expect(shown()).toHaveLength(ROWS.length))
  })

  it('keeps a saved choice: a status chosen before a reload is the chosen card after it', async () => {
    await renderPanel('operator-a')
    await tap('Awaiting new slot')
    cleanup()
    await renderPanel('operator-a')
    expect(pressed()).toEqual(['Awaiting new slot'])
  })
})

describe('the chosen card is scrolled into view inside the strip', () => {
  /** A strip 300px wide holding nine 90px cards, scrolled to `scrollLeft`. */
  function fakeStrip(activeIndex, scrollLeft = 0) {
    const el = document.createElement('div')
    Object.defineProperty(el, 'clientWidth', { value: 300 })
    Object.defineProperty(el, 'scrollWidth', { value: 9 * 98, configurable: true })
    el.scrollLeft = scrollLeft
    el.getBoundingClientRect = () => ({ left: 10, right: 310 })
    for (let i = 0; i < 9; i += 1) {
      const c = document.createElement('button')
      c.className = `ops-dash-kpi${i === activeIndex ? ' ops-dash-kpi--active' : ''}`
      c.getBoundingClientRect = () => ({ left: 10 + i * 98 - el.scrollLeft, right: 10 + i * 98 + 90 - el.scrollLeft })
      c.scrollIntoView = vi.fn()
      el.appendChild(c)
    }
    return el
  }

  it('scrolls right to a card past the edge, with room around it', () => {
    const el = fakeStrip(8)
    revealActiveStatus(el)
    // Card 8 ends at 794 + 90 = 884 in strip space; the strip shows 300 of it.
    expect(el.scrollLeft).toBe(8 * 98 + 90 - 300 + 8)
  })

  it('scrolls back left to a card before the edge', () => {
    const el = fakeStrip(0, 400)
    revealActiveStatus(el)
    // Back to the start: the first card cannot have room before it.
    expect(el.scrollLeft).toBe(0)
  })

  it('leaves the strip alone when the card already shows whole, or nothing overflows', () => {
    const shownCard = fakeStrip(1, 0)
    revealActiveStatus(shownCard)
    expect(shownCard.scrollLeft).toBe(0)
    const wide = fakeStrip(8)
    Object.defineProperty(wide, 'scrollWidth', { value: 300 })
    revealActiveStatus(wide)
    expect(wide.scrollLeft).toBe(0)
    revealActiveStatus(null)
  })

  it('brings a card focused from the keyboard into view the same way', () => {
    const el = fakeStrip(0)
    revealStatusCard(el, el.children[4])
    // Card 4 spans 392-482 in strip space.
    expect(el.scrollLeft).toBe(4 * 98 + 90 - 300 + 8)
  })

  it('never moves the page: no scrollIntoView', () => {
    const el = fakeStrip(8)
    revealActiveStatus(el)
    for (const c of el.children) expect(c.scrollIntoView).not.toHaveBeenCalled()
  })
})

describe('desktop and tablet are unchanged', () => {
  for (const kind of ['desktop', 'tablet']) {
    it(`shows the same nine counters, in order, and no sheet on ${kind}`, async () => {
      setWidth(kind)
      await renderPanel()
      expect(cards().map(label)).toEqual(NINE)
      expect(pressed()).toEqual(['Scheduled'])
      expect(screen.queryByRole('dialog', { name: 'Filters and sort' })).toBeNull()
      await tap('Cancelled')
      expect(pressed()).toEqual(['Cancelled'])
      await waitFor(() => expect(shown()).toEqual([]))
    })
  }
})

describe('the strip\'s phone rules', () => {
  /** Top-level blocks of the stylesheet: [prelude, body]. */
  function blocks(css) {
    const out = []
    let depth = 0, start = 0, prelude = ''
    for (let i = 0; i < css.length; i += 1) {
      if (css[i] === '{') { if (depth === 0) { prelude = css.slice(start, i).trim(); start = i + 1 } depth += 1 }
      else if (css[i] === '}') { depth -= 1; if (depth === 0) { out.push([prelude, css.slice(start, i)]); start = i + 1 } }
    }
    return out
  }
  const plain = MOBILE_CSS.replace(/\/\*[\s\S]*?\*\//g, '')
  const rule = selector => {
    const re = new RegExp(`(^|\\n)\\s*${selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}\\s*\\{([^}]*)\\}`)
    return re.exec(plain)?.[2] || ''
  }

  it('sit only inside the phone query', () => {
    for (const [prelude, body] of blocks(plain)) {
      if (!body.includes('.ops-topbar__kpis')) continue
      expect(prelude).toMatch(/^@media \(max-width: (\d+)px\)$/)
      expect(Number(/(\d+)px/.exec(prelude)[1])).toBeLessThanOrEqual(767)
    }
  })

  it('make one row that scrolls sideways on its own, not a four-column grid', () => {
    const strip = rule('.daily-ops-page .ops-topbar__kpis')
    expect(strip).toMatch(/display:\s*flex/)
    expect(strip).toMatch(/flex-wrap:\s*nowrap/)
    expect(strip).toMatch(/overflow-x:\s*auto/)
    expect(strip).toMatch(/overscroll-behavior-x:\s*contain/)
    // Snapping pulled the strip back after it revealed the chosen card.
    expect(strip).toMatch(/scroll-snap-type:\s*none/)
    expect(strip).toMatch(/max-width:\s*100%/)
    expect(strip).toMatch(/min-width:\s*0/)
    expect(plain).not.toMatch(/\.ops-topbar__kpis\s*\{[^}]*grid-template-columns/)
  })

  it('keep every card at least 44px tall and never narrower than its label', () => {
    const c = rule('.daily-ops-page .ops-topbar__kpis .ops-dash-kpi')
    expect(Number(/min-height:\s*(\d+)px/.exec(c)[1])).toBeGreaterThanOrEqual(44)
    expect(c).toMatch(/flex:\s*0 0 auto/)
    const l = rule('.daily-ops-page .ops-topbar__kpis .ops-dash-kpi__label')
    expect(l).toMatch(/white-space:\s*nowrap/)
    expect(l).not.toMatch(/text-overflow:\s*ellipsis/)
  })

  it('show where keyboard focus is', () => {
    expect(rule('.daily-ops-page .ops-topbar__kpis .ops-dash-kpi:focus-visible')).toMatch(/outline:/)
  })
})
