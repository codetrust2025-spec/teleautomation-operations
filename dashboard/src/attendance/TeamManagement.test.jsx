import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AttendancePanel } from './AttendancePanel.jsx'
import { TeamManagement, leavingMonth } from './TeamManagement.jsx'
import { captureLayout } from '../test/captureLayout.js'

let authValue
let attendanceValue
vi.mock('../context/AuthContext.jsx', () => ({ useAuth: () => authValue }))
vi.mock('./AttendanceContext.jsx', () => ({ useAttendance: () => attendanceValue }))

// Synthetic team: one active member with a sign-in, one former member who is
// still owed money and whose open-ended salary is still being counted.
const ACTIVE = {
  id: 'referrer-alpha-member', name: 'Alpha Member', aliases: [], status: 'active',
  lifecycle_status: 'ACTIVE', inactive_effective_month: null, leaving_month: null,
  last_working_date: null, lifecycle_history: [], in_registry: true, role: 'Handler',
  sign_in: 'enabled', warnings: [], salary: null,
  logins: [{ username: 'alpha', account_id: 'handler:alpha', sign_in_enabled: true }],
  balance: { month: '2026-12', net_payable: 0 },
}
const FORMER = {
  id: 'referrer-beta-member', name: 'Beta Member', aliases: [], status: 'former',
  lifecycle_status: 'INACTIVE', inactive_effective_month: '2026-10', leaving_month: null,
  last_working_date: '2026-09-30', in_registry: true, role: 'Handler', sign_in: 'disabled',
  lifecycle_history: [{ at: '2026-10-08T19:59:32Z', by: 'operations_admin', to_status: 'INACTIVE', effective_month: '2026-10', note: '' }],
  logins: [{ username: 'beta', account_id: 'handler:beta', sign_in_enabled: false, disabled_at: '2026-12-14T05:00:00Z' }],
  salary: {
    monthly_salary: 40000, active_from: '2026-09', active_until: null,
    after_leaving: { months: 3, monthly_salary: 40000, amount: 120000, from_month: '2026-10', through_month: '2026-12', salary_end_month: null },
  },
  warnings: [{ code: 'salary_after_leaving', message: 'Salary is still counted for 3 month(s).' }],
  balance: { month: '2026-12', net_payable: 80000 },
}

function teamPayload(status, extra = {}) {
  const members = status === 'active' ? [ACTIVE] : status === 'former' ? [FORMER] : [ACTIVE, FORMER]
  return {
    status: 'ok', filter: status, current_month: '2026-12',
    counts: { active: 1, former: 1, all: 2, with_sign_in: 1 },
    members, balance_error: null,
    attendance_global_shutdown: { active: true, global_active: true, event: { occurred_at: '2026-10-11T10:57:11Z' } },
    ...extra,
  }
}

function routeFetch(overrides = {}) {
  return vi.fn(async (url, options = {}) => {
    const path = String(url)
    for (const [needle, handler] of Object.entries(overrides)) {
      if (path.includes(needle)) return { ok: true, json: async () => handler(path, options) }
    }
    if (path.includes('/attendance/admin/team/audit')) return { ok: true, json: async () => ({ status: 'ok', events: [] }) }
    if (path.includes('/attendance/admin/team?status=')) {
      const status = new URL(path, 'http://x').searchParams.get('status')
      return { ok: true, json: async () => teamPayload(status) }
    }
    if (path.includes('/attendance/admin/shutdowns')) return { ok: true, json: async () => ({ global: { active: true }, handlers: {}, audit_events: [] }) }
    if (path.includes('/attendance/admin/users')) return { ok: true, json: async () => ({ users: [], findings: null }) }
    if (path.includes('/attendance/admin/overview')) return { ok: true, json: async () => ({ users: [] }) }
    if (path.includes('/attendance/admin/history')) {
      return { ok: true, json: async () => ({ profile: { display_name: 'Beta Member', account_id: 'handler:beta' }, eligibility: null, records: [] }) }
    }
    if (path.includes('/attendance/holidays')) return { ok: true, json: async () => ({ holidays: [] }) }
    if (path.includes('/attendance/salary-recommendations')) return { ok: true, json: async () => ({ recommendations: [] }) }
    return { ok: true, json: async () => ({}) }
  })
}

const teamCalls = () => fetch.mock.calls.map(([url, options]) => ({ url: String(url), options: options || {} }))
  .filter(call => call.url.includes('/attendance/admin/team'))

describe('team management', () => {
  afterEach(() => cleanup())
  beforeEach(() => {
    authValue = { role: 'admin', displayName: 'Operations Admin' }
    attendanceValue = { loading: false, error: '', refresh: vi.fn(), data: { popup: { attendance_date: '2026-12-14' } } }
    vi.stubGlobal('fetch', routeFetch())
  })

  it('the last working day decides the first month out, across a year end', () => {
    expect(leavingMonth('2026-09-15')).toBe('2026-10')
    expect(leavingMonth('2026-09-30')).toBe('2026-10')
    expect(leavingMonth('2026-12-31')).toBe('2027-01')
    expect(leavingMonth('')).toBe('')
  })

  it('shows active members by default and former members only when asked', async () => {
    render(<TeamManagement />)
    expect(await screen.findByText('Alpha Member')).toBeInTheDocument()
    expect(screen.queryByText('Beta Member')).not.toBeInTheDocument()
    expect(teamCalls()[0].url).toContain('/attendance/admin/team?status=active')
    expect(screen.getByRole('tab', { name: 'Active 1' })).toHaveAttribute('aria-selected', 'true')

    fireEvent.click(screen.getByRole('tab', { name: 'Former 1' }))
    expect(await screen.findByText('Beta Member')).toBeInTheDocument()
    expect(screen.queryByText('Alpha Member')).not.toBeInTheDocument()
    expect(teamCalls().at(-1).url).toContain('status=former')
    // History and money stay in view for a former member.
    expect(screen.getByText('Former · from Oct 2026')).toBeInTheDocument()
    expect(screen.getByText('₹80,000 owed')).toBeInTheDocument()
    expect(screen.getByText(/Salary is still counted/)).toBeInTheDocument()

    fireEvent.click(screen.getByRole('tab', { name: 'All 2' }))
    expect(await screen.findByText('Alpha Member')).toBeInTheDocument()
    expect(screen.getByText('Beta Member')).toBeInTheDocument()
    captureLayout('attendance-team-all')
  })

  it('states the global shutdown and the empty attendance list without offering to change them', async () => {
    vi.stubGlobal('fetch', routeFetch({ '/attendance/admin/team?status=': () => teamPayload('active', { counts: { active: 1, former: 1, all: 2, with_sign_in: 0 } }) }))
    render(<TeamManagement />)
    // Owner, 16 Dec 2026: the state alone, no explanation after it.
    expect(await screen.findByText(/^Attendance shut down for everyone/)).toBeInTheDocument()
    // Each row's Sign-in column says it; no banner repeats it for everyone.
    expect(screen.queryByText('No team member has a sign-in')).not.toBeInTheDocument()
    expect(screen.queryByText(/removes no one|administrator’s|Use Edit/)).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Reactivate global/ })).not.toBeInTheDocument()
  })

  it('offboards only with a last working day and the typed name, and says what is kept', async () => {
    const offboard = vi.fn(() => ({ status: 'ok', member: { ...ACTIVE, status: 'former' } }))
    vi.stubGlobal('fetch', routeFetch({ '/offboard': (_path, options) => offboard(JSON.parse(options.body)) }))
    render(<TeamManagement />)
    fireEvent.click(await screen.findByRole('button', { name: 'Offboard' }))
    const dialog = await screen.findByRole('dialog', { name: 'Offboard Alpha Member' })
    const submit = within(dialog).getByRole('button', { name: 'Offboard' })
    expect(submit).toBeDisabled()

    fireEvent.change(within(dialog).getByLabelText('Confirmed last working day'), { target: { value: '2026-09-15' } })
    expect(within(dialog).getByText('Oct 2026')).toBeInTheDocument()
    expect(within(dialog).getByText(/^Balance:/)).toBeInTheDocument()
    expect(within(dialog).getByRole('checkbox', { name: /^Switch off sign-in/ })).toBeChecked()
    expect(submit).toBeDisabled()

    fireEvent.change(within(dialog).getByLabelText('Type Alpha Member to confirm'), { target: { value: 'alpha member' } })
    expect(submit).toBeEnabled()
    captureLayout('attendance-team-offboard')
    fireEvent.click(submit)
    await waitFor(() => expect(offboard).toHaveBeenCalledTimes(1))
    expect(offboard.mock.calls[0][0]).toEqual({
      last_working_date: '2026-09-15', end_sign_in: true, note: '', confirm_name: 'alpha member',
    })
    const [call] = teamCalls().filter(c => c.url.includes('/offboard'))
    expect(call.url).toContain('/attendance/admin/team/referrer-alpha-member/offboard')
    expect(call.options.method).toBe('POST')
    expect(await screen.findByText('Alpha Member is a former member from Oct 2026.')).toBeInTheDocument()
  })

  it('reactivates with sign-in restored only when ticked', async () => {
    const reactivate = vi.fn(() => ({ status: 'ok', member: FORMER }))
    vi.stubGlobal('fetch', routeFetch({ '/reactivate': (_path, options) => reactivate(JSON.parse(options.body)) }))
    render(<TeamManagement />)
    fireEvent.click(await screen.findByRole('tab', { name: 'Former 1' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Reactivate' }))
    const dialog = await screen.findByRole('dialog', { name: 'Reactivate Beta Member' })
    const submit = within(dialog).getByRole('button', { name: 'Reactivate' })
    expect(submit).toBeDisabled()
    fireEvent.change(within(dialog).getByLabelText('Type Beta Member to confirm'), { target: { value: 'Beta Member' } })
    fireEvent.click(submit)
    await waitFor(() => expect(reactivate).toHaveBeenCalledTimes(1))
    expect(reactivate.mock.calls[0][0]).toMatchObject({ restore_sign_in: false, confirm_name: 'Beta Member' })
  })

  it('refused changes show the server reason and close nothing', async () => {
    vi.stubGlobal('fetch', vi.fn(async (url, options = {}) => {
      if (String(url).includes('/attendance/admin/team?status=')) return { ok: true, json: async () => teamPayload('active') }
      if (options.method === 'POST') return { ok: false, json: async () => ({ detail: "'Alpha Member' matches Alpha Member, who is already in the team list (active)." }) }
      return { ok: true, json: async () => ({}) }
    }))
    // Inside the shell, + Add member is in the page header and opens the same form.
    const slot = document.createElement('div')
    slot.id = 'page-header-actions'
    document.body.appendChild(slot)
    render(<TeamManagement />)
    fireEvent.click(await within(slot).findByRole('button', { name: 'Add member' }))
    slot.remove()
    const dialog = await screen.findByRole('dialog', { name: 'Add team member' })
    fireEvent.change(within(dialog).getByLabelText('Name'), { target: { value: 'Alpha Member' } })
    // A password is only asked for with a username.
    expect(within(dialog).getByLabelText('Password')).toBeDisabled()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add member' }))
    expect(await within(dialog).findByText(/already in the team list/)).toBeInTheDocument()
    expect(screen.getByRole('dialog', { name: 'Add team member' })).toBeInTheDocument()
  })

  it('never puts a password in a rendered page', async () => {
    render(<TeamManagement />)
    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }))
    const dialog = await screen.findByRole('dialog', { name: 'Edit Alpha Member' })
    expect(within(dialog).getByLabelText('New password (leave blank to keep)')).toHaveAttribute('type', 'password')
    expect(within(dialog).getByLabelText('Sign-in username')).toHaveValue('alpha')
  })

  it("a former member's history opens their attendance history in the panel", async () => {
    render(<AttendancePanel />)
    fireEvent.click(await screen.findByRole('tab', { name: 'Former 1' }))
    await screen.findByText('Beta Member')
    fireEvent.click(screen.getByRole('button', { name: 'History' }))
    const dialog = await screen.findByRole('dialog', { name: 'Beta Member: history' })
    expect(within(dialog).getByText(/3 month\(s\), ₹1,20,000/)).toBeInTheDocument()
    expect(within(dialog).getByText('Left from Oct 2026')).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Attendance history' }))
    expect(await screen.findByRole('heading', { name: 'Beta Member attendance history' })).toBeInTheDocument()
    expect(fetch.mock.calls.some(([url]) => String(url).includes('/attendance/admin/history?account_id=handler%3Abeta'))).toBe(true)
  })

  it('is not part of a handler’s Attendance page', async () => {
    authValue = { role: 'handler', displayName: 'Alpha Member' }
    attendanceValue = { loading: false, error: '', refresh: vi.fn(), data: { popup: { attendance_date: '2026-12-14' } } }
    render(<AttendancePanel />)
    await waitFor(() => expect(fetch).toHaveBeenCalled())
    expect(screen.queryByRole('heading', { name: 'Team management' })).not.toBeInTheDocument()
    expect(teamCalls()).toEqual([])
  })
})
