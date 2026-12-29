/**
 * Daily Ops Status filter (owner, 20 Dec 2026; mockup 15 Nov).
 *
 * - A control of its own between Profile + Round and Filters.
 * - It lists the values the Status column shows -- Pending, Attended, Not
 *   attended, Technical issue, Cancelled, Rescheduled, Awaiting new slot,
 *   Re-Service -- in the column's pills, each with its count. One at a time:
 *   it is the counters' choice, and a second click lets it go.
 * - Feedback (Good, Excellent, Average, Needs Improvement, Negative, several
 *   at once) is offered for Attended and only for it, counted over the
 *   attended rows, in a panel beside the statuses (21 Dec 2026), not below
 *   Attended; choosing anything else -- in the menu, on a counter, with
 *   Reset -- clears it.
 * - Every click applies at once to the table and the counters, without a new
 *   request; no Apply and no Clear All (the page Reset clears it).
 * Names are invented.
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

import { DailyOpsPanel } from './DailyOpsPanel.jsx'
import { StatusFilter } from './FeedbackStatusFilter.jsx'
import { countFeedback, filterByFeedback } from './feedbackScale.js'
import { INTERVIEW_STATUSES } from './interviewStatuses.js'

const CSS = readFileSync(join(dirname(fileURLToPath(import.meta.url)), '..', 'dailyOps.css'), 'utf-8').replace(/\r\n/g, '\n')
const TODAY = '2026-10-06'
let calls

function jsonResponse(body) {
  return { ok: true, status: 200, headers: { get: () => 'application/json' }, json: async () => body }
}

// Seven attended (three Good, one Excellent, one Average, one Negative, one
// legacy Positive), two still pending, one not attended that carries a stray
// Good, and one cancelled.
const ROWS = [
  ['Asha', 'attended', 'good', 'L1'], ['Bala', 'attended', 'good', 'L2'], ['Chitra', 'attended', 'good', 'L1'],
  ['Dev', 'attended', 'excellent', 'L2'], ['Esha', 'attended', 'average', 'L1'], ['Farah', 'attended', 'negative', 'HR'],
  ['Gopi', 'attended', 'positive', 'L1'], ['Hema', '', '', 'L1'], ['Ishan', '', '', 'L2'],
  ['Jaya', 'not_attended', 'good', 'L1'], ['Kiran', 'cancelled', '', 'L2'],
].map(([first, status, feedback, round], i) => ({
  id: `r${i}`, name: `${first} Testname`, phone: `90000005${String(i).padStart(2, '0')}`, date: TODAY,
  time: `${9 + i}:00`, time_end: `${9 + i}:30`, technology: 'Java', interview_round: round,
  interview_attendee: 'Staff One', interview_attendance_status: status, interview_feedback: feedback,
  interview_attendance_remark: feedback ? 'went well' : '',
}))
const NAMES = ROWS.map(r => r.name)
const names = (...firsts) => firsts.map(first => `${first} Testname`)

function mockFetch() {
  calls = []
  vi.stubGlobal('fetch', vi.fn(async (input) => {
    const url = new URL(String(input), 'http://localhost')
    calls.push(url)
    const rounds = url.searchParams.getAll('round')
    const rows = ROWS.filter(r => !rounds.length || rounds.includes(r.interview_round))
    if (url.pathname.endsWith('/interviews/global')) {
      return jsonResponse({
        status: 'ok',
        interviews: { by_candidate: ROWS.map(r => ({ name: r.name, scheduled: 1 })), by_technology: [] },
        booking_overview: { total: rows.length, by_candidate: [], by_level: [], by_technology: [] },
      })
    }
    if (/\/interviews\/(daily|monitor)$/.test(url.pathname)) {
      return jsonResponse({ status: 'ok', interviews: rows, count: rows.length, awaiting_interviews: [] })
    }
    return jsonResponse({ status: 'ok' })
  }))
}

const rosterCalls = () => calls.filter(u => /\/interviews\/(daily|monitor)$/.test(u.pathname))
const shown = () => [...document.querySelectorAll('.ops-interview-table tbody tr')]
  .map(tr => NAMES.find(name => tr.textContent.includes(name))).filter(Boolean)
const openMenu = () => fireEvent.click(screen.getByRole('button', { name: /^Status filter/ }))
const statuses = () => screen.getByRole('radiogroup', { name: 'Interview status' })
const statusOptions = () => within(statuses()).getAllByRole('radio').map(b => b.getAttribute('aria-label'))
const choose = label => fireEvent.click(within(statuses()).getByRole('radio', { name: new RegExp(`^${label} \\(`) }))
const feedbackGroup = () => screen.queryByRole('group', { name: 'Attended feedback' })
const feedbackOptions = () => within(feedbackGroup()).getAllByRole('checkbox').map(b => b.getAttribute('aria-label'))
const tick = label => fireEvent.click(within(feedbackGroup()).getByRole('checkbox', { name: new RegExp(`^${label} \\(`) }))
const counter = label => screen.getByRole('button', { name: new RegExp(`^${label}(?! Status)`) })

async function renderPanel() {
  render(<DailyOpsPanel />)
  await waitFor(() => expect(shown()).toContain('Asha Testname'))
  await act(async () => { await Promise.resolve() })
}

/** The list, not the opening view's today counters (Phase 2, F4). */
async function renderToday() {
  await renderPanel()
  fireEvent.click(screen.getByRole('button', { name: /^Today$/ }))
  await waitFor(() => expect(rosterCalls().at(-1).searchParams.get('date')).toBe(TODAY))
  await waitFor(() => expect(shown()).toHaveLength(ROWS.length))
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  vi.setSystemTime(new Date(`${TODAY}T06:00:00Z`))
  mockFetch()
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('feedback helpers', () => {
  it('counts each stored value and leaves rows with none out', () => {
    expect(countFeedback(ROWS)).toEqual({ good: 4, excellent: 1, average: 1, negative: 1, positive: 1 })
  })

  it('keeps any of the chosen values, and everything when none is chosen', () => {
    expect(filterByFeedback(ROWS, ['excellent', 'negative']).map(r => r.name)).toEqual(names('Dev', 'Farah'))
    expect(filterByFeedback(ROWS, [])).toHaveLength(ROWS.length)
  })
})

describe('the Status control', () => {
  it('lists the values the Status column shows, in its pills, with counts, and no Apply or Clear', () => {
    render(<StatusFilter statusCounts={{ pending_count: 2, attended_count: 7, cancelled_count: 1 }} />)
    openMenu()
    expect(statusOptions()).toEqual([
      'Pending (2)', 'Attended (7)', 'Not attended (0)', 'Technical issue (0)',
      'Cancelled (1)', 'Rescheduled (0)', 'Awaiting new slot (0)', 'Re-Service (0)',
    ])
    // The very pill the Status column draws for each.
    const pills = [...document.querySelectorAll('.ops-status-filter-pill')]
    expect(pills.map(p => p.textContent)).toEqual(INTERVIEW_STATUSES.map(s => s.label))
    expect(pills.map(p => p.className.match(/ops-attendance-status--(\w+)/)[1])).toEqual(INTERVIEW_STATUSES.map(s => s.tone))
    // No feedback until Attended is chosen; none of the old feedback-only list.
    expect(feedbackGroup()).toBeNull()
    expect(screen.queryByRole('checkbox')).toBeNull()
    expect(screen.queryByRole('button', { name: /clear|all statuses/i })).toBeNull()
    expect(screen.queryByRole('button', { name: /^Apply/ })).toBeNull()
  })

  it('offers feedback for Attended in a panel beside the statuses, and for no other status', () => {
    const feedbackCounts = { good: 3, excellent: 1 }
    for (const entry of INTERVIEW_STATUSES.filter(s => s.filterValue !== 'attended')) {
      render(<StatusFilter status={entry.filterValue} feedback={['good']} feedbackCounts={feedbackCounts} />)
      openMenu()
      expect(feedbackGroup(), entry.label).toBeNull()
      cleanup()
    }
    render(<StatusFilter status="attended" feedbackCounts={feedbackCounts} />)
    openMenu()
    expect(feedbackOptions()).toEqual(['Good (3)', 'Excellent (1)', 'Average (0)', 'Needs Improvement (0)', 'Negative (0)'])
    // Beside the list, not inside it: every status stays in one unbroken
    // column (owner, 21 Dec: not expanding below Attended), and the menu
    // widens to hold the panel.
    const block = feedbackGroup().closest('.ops-status-filter-feedback')
    expect(statuses().contains(block)).toBe(false)
    expect(block.previousElementSibling).toBe(statuses())
    expect(block.parentElement.className).toContain('ops-status-filter--with-feedback')
    expect([...statuses().children].map(row => row.textContent.replace(/\s*\(\d+\)$/, '')))
      .toEqual(INTERVIEW_STATUSES.map(entry => entry.label))
    expect(document.querySelector('.ops-feedback-filter-menu').className).toContain('ops-feedback-filter-menu--with-feedback')
    const pills = [...block.querySelectorAll('.ops-feedback-filter-pill')]
    expect(pills.map(p => p.className.match(/ops-feedback-pill--(\w+)/)[1]))
      .toEqual(['positive', 'excellent', 'caution', 'warning', 'negative'])
  })

  it('chooses one status at a time, and a second click lets it go', () => {
    const onStatusChange = vi.fn()
    const { rerender } = render(<StatusFilter onStatusChange={onStatusChange} />)
    openMenu()
    choose('Not attended')
    expect(onStatusChange).toHaveBeenLastCalledWith('not_attended')
    rerender(<StatusFilter status="not_attended" onStatusChange={onStatusChange} />)
    expect(within(statuses()).getAllByRole('radio').filter(r => r.checked).map(r => r.value)).toEqual(['not_attended'])
    choose('Attended')
    expect(onStatusChange).toHaveBeenLastCalledWith('attended')
    rerender(<StatusFilter status="attended" onStatusChange={onStatusChange} />)
    choose('Attended')
    expect(onStatusChange).toHaveBeenLastCalledWith('')
  })

  it('emits feedback on every click, in the menu order', () => {
    const onFeedbackChange = vi.fn()
    const view = feedback => <StatusFilter status="attended" feedback={feedback} onFeedbackChange={onFeedbackChange} />
    const { rerender } = render(view([]))
    openMenu()
    tick('Negative')
    expect(onFeedbackChange).toHaveBeenLastCalledWith(['negative'])
    rerender(view(['negative']))
    tick('Good')
    expect(onFeedbackChange).toHaveBeenLastCalledWith(['good', 'negative'])
    rerender(view(['good', 'negative']))
    tick('Good')
    expect(onFeedbackChange).toHaveBeenLastCalledWith(['negative'])
  })

  it('counts the status and its feedback on the button, and no feedback under another status', () => {
    render(<StatusFilter status="attended" feedback={['good', 'excellent']} />)
    const button = screen.getByRole('button', { name: 'Status filter (3 selected)' })
    expect(button.textContent).toContain('(3)')
    expect(button.title).toBe('Status: Attended · Good, Excellent')
    cleanup()
    render(<StatusFilter status="cancelled" feedback={['good']} />)
    expect(screen.getByRole('button', { name: 'Status filter (1 selected)' }).title).toBe('Status: Cancelled')
  })

  it('lists a stored value off the scale (legacy Positive) under Attended while rows carry it', () => {
    render(<StatusFilter status="attended" feedbackCounts={{ good: 1, positive: 2 }} />)
    openMenu()
    expect(feedbackOptions().at(-1)).toBe('Positive (2)')
  })

  it('lays the feedback panel beside the statuses in a wider menu, and after them on a narrow phone', () => {
    render(<StatusFilter status="cancelled" />)
    openMenu()
    expect(document.querySelector('.ops-feedback-filter-menu').className).not.toContain('--with-feedback')
    expect(document.querySelector('.ops-status-filter').className).not.toContain('--with-feedback')

    const rule = selector => new RegExp(`(^|\\n)${selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')} \\{([^}]*)\\}`).exec(CSS)?.[2] || ''
    expect(rule('.ops-feedback-filter-menu')).toMatch(/width: 260px/)
    expect(rule('.ops-feedback-filter-menu.ops-feedback-filter-menu--with-feedback')).toMatch(/width: 520px/)
    expect(rule('.ops-status-filter--with-feedback')).toMatch(/display: grid;[\s\S]*grid-template-columns: minmax\(0, 1fr\) minmax\(0, 1fr\)/)
    expect(rule('.ops-status-filter-feedback')).toMatch(/border-left: 1px solid/)
    // Under 600px (only a phone's Profile + Round sheet): one column, the panel after the list.
    const narrow = /@media \(max-width: 599px\) \{\n {2}\.ops-status-filter--with-feedback \{ ([^}]*)\}/.exec(CSS)?.[1]
    expect(narrow).toMatch(/grid-template-columns: minmax\(0, 1fr\);/)
    // Short windows: tighter rows, so the eight statuses fit without scrolling.
    expect(CSS).toMatch(/@media \(min-width: 768px\) and \(max-height: 700px\) \{\n {2}\.ops-feedback-filter-menu \.ops-feedback-filter-option \{ min-height: 32px; \}/)
    // The old nested block's indent is gone.
    expect(CSS).not.toMatch(/margin: 2px 0 6px 14px/)
  })

  it('draws the status choice round, and centres every badge in its row', () => {
    expect(CSS).toMatch(/\.ops-levels-option__box--radio \{ border-radius: 50%; \}/)
    expect(CSS).toMatch(/\.ops-status-filter-list \.ops-status-filter-pill \{ align-self: center;/)
    // Live 15 Nov: each badge sat 0px from the top of its row, 24px from the bottom.
    expect(CSS).toMatch(/\.ops-feedback-pill\{[^}]*align-self:flex-start/)
    const rule = /\.ops-feedback-filter-list \.ops-feedback-filter-pill \{([^}]*)\}/.exec(CSS)?.[1]
    expect(rule).toMatch(/align-self:\s*center/)
  })
})

describe('on the Daily Ops page', () => {
  it('sits between Profile + Round and Filters', async () => {
    await renderPanel()
    const triggers = [...document.querySelectorAll('.ops-roster-controls button')].map(b => b.getAttribute('aria-label') || b.textContent.trim())
    const profile = triggers.findIndex(t => /^Profile \+ Round/.test(t))
    const status = triggers.findIndex(t => /^Status filter/.test(t))
    const filters = triggers.findIndex(t => /^Filters/.test(t))
    expect(profile).toBeGreaterThan(-1)
    expect(status).toBe(profile + 1)
    expect(filters).toBeGreaterThan(status)
  })

  it('counts each status exactly as the Status column shows it', async () => {
    await renderToday()
    openMenu()
    expect(statusOptions()).toEqual([
      'Pending (2)', 'Attended (7)', 'Not attended (1)', 'Technical issue (0)',
      'Cancelled (1)', 'Rescheduled (0)', 'Awaiting new slot (0)', 'Re-Service (0)',
    ])
    const column = [...document.querySelectorAll('.ops-interview-table td[data-label="Status"] .ops-attendance-status')].map(p => p.textContent)
    for (const entry of INTERVIEW_STATUSES) {
      const listed = Number(within(statuses()).getByRole('radio', { name: new RegExp(`^${entry.label} \\(`) }).getAttribute('aria-label').match(/\((\d+)\)$/)[1])
      expect(listed, entry.label).toBe(column.filter(text => text === entry.label).length)
    }
  })

  it('counts feedback over the attended rows only', async () => {
    await renderToday()
    openMenu()
    choose('Attended')
    // Not attended's stray Good is not offered as an attended Good.
    expect(feedbackOptions()).toEqual(['Good (3)', 'Excellent (1)', 'Average (1)', 'Needs Improvement (0)', 'Negative (1)', 'Positive (1)'])
  })

  it('applies a status at once, as its counter does, with no new request', async () => {
    await renderToday()
    const before = rosterCalls().length
    openMenu()
    choose('Not attended')
    expect(shown()).toEqual(names('Jaya'))
    expect(counter('Not attended').getAttribute('aria-pressed')).toBe('true')
    // And the other way: a counter is the menu's choice too.
    fireEvent.click(counter('Cancelled'))
    expect(shown()).toEqual(names('Kiran'))
    expect(within(statuses()).getByRole('radio', { name: /^Cancelled \(/ }).checked).toBe(true)
    expect(rosterCalls().length).toBe(before)
  })

  it('narrows Attended by its feedback, and clears the feedback when Attended is let go', async () => {
    await renderToday()
    openMenu()
    choose('Attended')
    // Latest to oldest, the Sort default (20 Dec 2026).
    expect(shown()).toEqual(names('Gopi', 'Farah', 'Esha', 'Dev', 'Chitra', 'Bala', 'Asha'))
    tick('Good')
    expect(shown()).toEqual(names('Chitra', 'Bala', 'Asha'))
    await waitFor(() => expect(counter('Attended').textContent.replace(/\D+/g, '')).toBe('3'))
    expect(screen.getByRole('button', { name: 'Status filter (2 selected)' })).toBeTruthy()

    // Cancelled has no feedback: were Good still applied, nothing would show.
    choose('Cancelled')
    expect(shown()).toEqual(names('Kiran'))
    expect(feedbackGroup()).toBeNull()
    expect(screen.getByRole('button', { name: 'Status filter (1 selected)' })).toBeTruthy()

    // Back to Attended: every feedback unticked, every attended row.
    choose('Attended')
    expect(feedbackOptions().every(label => !within(feedbackGroup()).getByRole('checkbox', { name: label }).checked)).toBe(true)
    expect(shown()).toHaveLength(7)
  })

  it('clears the feedback when a counter picks another status, or Attended is clicked again', async () => {
    await renderToday()
    openMenu()
    choose('Attended')
    tick('Excellent')
    expect(shown()).toEqual(names('Dev'))

    fireEvent.click(counter('Pending'))
    expect(shown()).toEqual(names('Ishan', 'Hema'))
    expect(feedbackGroup()).toBeNull()
    choose('Attended')
    expect(shown()).toHaveLength(7)

    tick('Good')
    expect(shown()).toEqual(names('Chitra', 'Bala', 'Asha'))
    choose('Attended')
    expect(shown()).toHaveLength(ROWS.length)
    expect(feedbackGroup()).toBeNull()
    expect(screen.getByRole('button', { name: 'Status filter' })).toBeTruthy()
  })

  it('says so when nothing matches', async () => {
    await renderToday()
    openMenu()
    choose('Attended')
    tick('Needs Improvement')
    expect(shown()).toEqual([])
    expect(screen.getByText(/Nothing matches status Needs Improvement/)).toBeInTheDocument()
  })

  it('works alongside Profile + Round: rounds go to the server, status narrows what comes back', async () => {
    await renderToday()
    openMenu()
    choose('Attended')
    tick('Good')
    fireEvent.keyDown(document, { key: 'Escape' })
    fireEvent.click(screen.getByRole('button', { name: /^Profile \+ Round/ }))
    fireEvent.click(within(screen.getByRole('group', { name: 'Interview rounds' })).getByRole('checkbox', { name: 'L1' }))
    await waitFor(() => expect(rosterCalls().at(-1).searchParams.getAll('round')).toEqual(['L1']))
    await waitFor(() => expect(shown()).toEqual(names('Chitra', 'Asha')))
    // The Status menu now counts the L1 rows.
    fireEvent.keyDown(document, { key: 'Escape' })
    openMenu()
    expect(statusOptions().slice(0, 3)).toEqual(['Pending (1)', 'Attended (4)', 'Not attended (1)'])
    expect(feedbackOptions().slice(0, 3)).toEqual(['Good (2)', 'Excellent (0)', 'Average (1)'])
  })

  it('does not tell the sidebar there is nothing pending when a feedback is ticked', async () => {
    await renderPanel()
    const seen = []
    const listener = e => seen.push(e.detail?.pendingCount)
    window.addEventListener('teleautomation:pending-work-changed', listener)
    openMenu()
    choose('Attended')
    tick('Good')
    await act(async () => { await Promise.resolve() })
    window.removeEventListener('teleautomation:pending-work-changed', listener)
    expect(seen).not.toContain(0)
  })

  it('is cleared by the page Reset, which counts the status and the feedback', async () => {
    await renderPanel()
    openMenu()
    choose('Attended')
    tick('Good')
    tick('Negative')
    fireEvent.keyDown(document, { key: 'Escape' })
    const reset = screen.getByRole('button', { name: /reset/i })
    expect(reset.textContent).toContain('2')
    fireEvent.click(reset)
    await waitFor(() => expect(shown()).toHaveLength(ROWS.length))
    expect(screen.getByRole('button', { name: 'Status filter' })).toBeInTheDocument()
  })
})
