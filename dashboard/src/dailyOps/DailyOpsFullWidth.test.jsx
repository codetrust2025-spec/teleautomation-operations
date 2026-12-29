/**
 * Daily Ops at full width (owner, 20 Dec 2026).
 *
 * On a 1920px screen the table stopped about 170px short of its frame: the
 * fixed layout's column widths added up to 84% plus the 88px thumbnail, and
 * Chrome left the rest empty whenever no section title row was on screen
 * (any picked period: This Month, This Year). From 1101px the table now sizes
 * its columns by what they hold and is exactly as wide as its frame; every
 * control stays on one row, the search box giving way and showing as much of
 * its placeholder as fits.
 *
 * jsdom performs no layout, so the widths themselves were measured in the
 * browser; these tests hold the rules and the markup that produce them.
 * Names are invented.
 */
import React, { useRef } from 'react'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { act, cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../context/AuthContext.jsx', () => ({
  useAuth: () => ({ role: 'admin', reference: '', enabled: false }),
}))
vi.mock('../context/ConfirmContext.jsx', () => ({
  useConfirm: () => ({ confirm: vi.fn(async () => true) }),
}))

import { DailyOpsPanel } from './DailyOpsPanel.jsx'
import { useFittingPlaceholder } from './fittingPlaceholder.js'

const here = dirname(fileURLToPath(import.meta.url))
const CSS = readFileSync(join(here, '..', 'dailyOps.css'), 'utf-8').replace(/\r\n/g, '\n')

/** Everything inside every `@media <query> {` block, nested braces kept. */
const media = query => {
  const head = `@media ${query} {`
  const found = []
  for (let at = CSS.indexOf(head); at !== -1; at = CSS.indexOf(head, at + 1)) {
    let depth = 0
    let end = at + head.length - 1
    for (; end < CSS.length; end += 1) {
      if (CSS[end] === '{') depth += 1
      else if (CSS[end] === '}' && (depth -= 1) === 0) break
    }
    found.push(CSS.slice(at + head.length, end))
  }
  return found.join('\n')
}

describe('the table from 1101px', () => {
  const desktop = media('(min-width: 1101px)')

  it('fills its frame exactly, with no floor and no sideways scroll', () => {
    // Auto layout: the columns share the whole width by what they hold.
    expect(desktop).toMatch(/\.ops-dash-table-wrap\.ta-table-responsive--cards \.ops-interview-table\.ops-dash-table--v3 \{ table-layout: auto; width: 100%; min-width: 0 !important; \}/)
    // The 940px floor stays for 901-1100px, where the table scrolls inside its
    // frame; from 1101px the rule above outranks it (one class more, both !important).
    expect(CSS).toContain('.ta-table-responsive--cards .ops-interview-table.ops-dash-table--v3 { min-width: 940px !important; }')
  })

  it('lets every column but the thumbnail size itself', () => {
    expect(desktop).toMatch(/\.ops-dash-table--v3 col\.ops-col:not\(\.ops-col--screenshot\) \{ width: auto; \}/)
    expect(CSS).toMatch(/col\.ops-col--screenshot\{width:88px\}/)
  })

  it('keeps the date and the time on one line, and wraps a long name or company instead of cutting it', () => {
    expect(desktop).toMatch(/tbody td\.ops-interview-date,\n\s*\.ops-dash-table--v3 tbody td\.ops-interview-time \{ white-space: nowrap; \}/)
    expect(desktop).toMatch(/td\[data-label="Candidate"\] strong,\n\s*\.ops-dash-table--v3 tbody td \.ops-interview-company__name \{ display: block; -webkit-line-clamp: none; overflow: visible; \}/)
  })

  it('stacks the time after its dash below 1280px, never inside a time', () => {
    const compact = media('(min-width: 1101px) and (max-width: 1279px)')
    expect(compact).toMatch(/\.ops-dash-table--v3 tbody td\.ops-interview-time \{ white-space: normal; \}/)
    expect(compact).toMatch(/\.ops-dash-table--v3 \.ops-interview-time__part \{ white-space: nowrap; \}/)
  })
})

describe('the time cell', () => {
  const TODAY = '2026-10-06'
  const ROWS = [
    { id: 'a', name: 'Asha Testname', phone: '9000000000', date: TODAY, time: '10:00', time_end: '10:30', technology: 'Python', interview_round: 'L1', interview_attendance_status: 'attended' },
    { id: 'b', name: 'Bala Testname', phone: '9000000001', date: TODAY, time: '', time_end: '', technology: 'Java', interview_round: 'L2', interview_attendance_status: 'attended' },
  ]
  const jsonResponse = body => ({ ok: true, status: 200, headers: { get: () => 'application/json' }, json: async () => body })

  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    vi.setSystemTime(new Date(`${TODAY}T06:00:00Z`))
    vi.stubGlobal('fetch', vi.fn(async input => {
      const url = new URL(String(input), 'http://localhost')
      if (url.pathname.endsWith('/interviews/global')) {
        return jsonResponse({ status: 'ok', interviews: {}, available_months: [], booking_overview: { total: 0, by_candidate: [], by_level: [], by_technology: [] } })
      }
      if (/\/interviews\/(daily|monitor)$/.test(url.pathname)) {
        return jsonResponse({ status: 'ok', interviews: ROWS, count: ROWS.length, awaiting_interviews: [] })
      }
      return jsonResponse({ status: 'ok' })
    }))
  })

  afterEach(() => {
    cleanup()
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  const timeCell = name => screen.getByText(name).closest('tr').querySelector('td[data-label="Time"]')

  it('reads as it did, in two pieces that each stay whole, inside one box', async () => {
    render(<DailyOpsPanel />)
    await waitFor(() => expect(screen.getByText('Asha Testname')).toBeInTheDocument())
    await act(async () => { await Promise.resolve() })

    const cell = timeCell('Asha Testname')
    expect(cell.textContent).toBe('10:00 AM – 10:30 AM')
    // One box: the phone and tablet cards lay their cells out as flex rows.
    const ranges = cell.querySelectorAll(':scope > .ops-interview-time__range')
    expect(ranges).toHaveLength(1)
    expect([...ranges[0].querySelectorAll('.ops-interview-time__part')].map(part => part.textContent))
      .toEqual(['10:00 AM –', '10:30 AM'])

    // No time: the dash, as before.
    expect(timeCell('Bala Testname').textContent).toBe('—')
    expect(timeCell('Bala Testname').querySelector('.ops-interview-time__range')).toBeNull()
  })
})

describe('the search placeholder', () => {
  const CHOICES = ['Search candidate or phone...', 'Search name or phone', 'Search']
  let width
  let observed

  function Probe({ fallback = 'fallback' }) {
    const ref = useRef(null)
    const placeholder = useFittingPlaceholder(ref, CHOICES, fallback)
    return <input ref={ref} aria-label="probe" placeholder={placeholder} />
  }

  beforeEach(() => {
    width = 400
    observed = []
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockImplementation(() => width)
    // Six pixels a character: the real page measures in the input's own font.
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(() => ({ font: '', measureText: text => ({ width: text.length * 6 }) }))
    vi.stubGlobal('ResizeObserver', class {
      constructor(callback) { this.callback = callback; observed.push(this) }
      observe() {}
      disconnect() {}
    })
  })

  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  const placeholder = () => screen.getByLabelText('probe').getAttribute('placeholder')
  const resizeTo = next => act(() => { width = next; observed.forEach(observer => observer.callback([])) })

  it('shows the longest that fits, and follows the box as it narrows and widens', () => {
    render(<Probe />)
    expect(placeholder()).toBe('Search candidate or phone...')
    resizeTo(130)
    expect(placeholder()).toBe('Search name or phone')
    resizeTo(60)
    expect(placeholder()).toBe('Search')
    // Down to its icon: nothing rather than a cut word.
    resizeTo(20)
    expect(placeholder()).toBe('')
    resizeTo(400)
    expect(placeholder()).toBe('Search candidate or phone...')
  })

  it('keeps the screen-width choice where the page cannot be measured', () => {
    vi.stubGlobal('ResizeObserver', undefined)
    render(<Probe fallback="Search name or phone" />)
    expect(placeholder()).toBe('Search name or phone')
  })
})
