import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { API } from '../config.js'
import { Button } from '../components/ui/Button.jsx'
import { Card } from '../components/ui/Card.jsx'
import { DataTable } from '../components/ui/DataTable.jsx'
import { Dialog } from '../components/ui/Dialog.jsx'
import { Alert, Badge, EmptyState } from '../components/ui/Feedback.jsx'
import { Field, FormRow, Input } from '../components/ui/Field.jsx'
import { List, ListRow } from '../components/ui/List.jsx'
import { Tabs } from '../components/ui/Tabs.jsx'
import { AddAction } from '../components/ui/AddAction.jsx'

/*
 * Team management (payroll administrator only; the server refuses anyone
 * else). A member is the name earnings are recorded under, with the sign-in,
 * salary and balance that hang off it. Offboarding records a confirmed last
 * working day, switches sign-in off and changes no financial record; a former
 * member's history and anything still owed stay in view.
 */

const TEAM_PAGE_SIZES = [10, 25, 50]
const money = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 })

async function json(response) {
  const payload = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(payload.detail || payload.message || 'Request failed')
  return payload
}

function send(path, method, body) {
  return fetch(`${API}${path}`, {
    method, credentials: 'include', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  }).then(json)
}

export function monthLabel(value) {
  if (!value) return ''
  const [year, month] = String(value).slice(0, 7).split('-').map(Number)
  if (!year || !month) return String(value)
  return new Date(year, month - 1, 1).toLocaleDateString('en-IN', { month: 'short', year: 'numeric' })
}

function dayLabel(value) {
  if (!value) return ''
  return new Date(`${String(value).slice(0, 10)}T00:00:00`).toLocaleDateString('en-IN', {
    day: '2-digit', month: 'short', year: 'numeric',
  })
}

/** The first month a member is out of current views: the month after their last working day. */
export function leavingMonth(lastWorkingDate) {
  const match = /^(\d{4})-(\d{2})-\d{2}$/.exec(String(lastWorkingDate || ''))
  if (!match) return ''
  const year = Number(match[1])
  const month = Number(match[2])
  return month === 12 ? `${year + 1}-01` : `${year}-${String(month + 1).padStart(2, '0')}`
}

function statusBadge(member) {
  if (member.status === 'former') {
    return <Badge tone="neutral">Former{member.inactive_effective_month ? ` · from ${monthLabel(member.inactive_effective_month)}` : ''}</Badge>
  }
  if (member.leaving_month) return <Badge tone="warning">Leaving · {monthLabel(member.leaving_month)}</Badge>
  return <Badge tone="success">Active</Badge>
}

function signInLabel(member) {
  if (member.sign_in === 'enabled') return 'Enabled'
  if (member.sign_in === 'disabled') return 'Off'
  return 'No sign-in'
}

function balanceCell(member) {
  const balance = member.balance
  if (!balance) return '—'
  if (balance.net_payable > 0) return <span className="attendance-team__owed">{money.format(balance.net_payable)} owed</span>
  if (balance.net_payable < 0) return `${money.format(-balance.net_payable)} to recover`
  return 'Settled'
}

const FILTERS = ['active', 'former', 'all']
const FILTER_LABELS = { active: 'Active', former: 'Former', all: 'All' }

export function TeamManagement({ onOpenAttendanceHistory, onChanged }) {
  const [filter, setFilter] = useState('active')
  const [payload, setPayload] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [dialog, setDialog] = useState(null)

  const load = useCallback(async (status = filter) => {
    setLoading(true)
    try {
      setPayload(await fetch(`${API}/attendance/admin/team?status=${status}`, { credentials: 'include' }).then(json))
      setError('')
    } catch (requestError) {
      setError(requestError.message)
    } finally {
      setLoading(false)
    }
  }, [filter])

  useEffect(() => { load(filter) }, [filter, load])

  const finish = async message => {
    setDialog(null)
    setNotice(message)
    await load(filter)
    onChanged?.()
  }

  const counts = payload?.counts || {}
  const members = payload?.members || []
  const globalShutdown = payload?.attendance_global_shutdown

  const columns = [
    {
      key: 'member', header: 'Member', primary: true,
      render: row => <>
        {row.name}
        {row.logins?.length > 0 && <small className="ui-table__note">{row.logins.map(login => login.username).join(', ')}</small>}
        {row.warnings?.map(warning => <small key={warning.code} className="ui-table__note attendance-team__warning">⚠ {warning.message}</small>)}
      </>,
    },
    { key: 'status', card: 'status', header: 'Status', render: statusBadge },
    { key: 'role', header: 'Role', render: row => row.role },
    { key: 'sign_in', header: 'Sign-in', render: signInLabel },
    { key: 'balance', header: `Payable balance${payload?.current_month ? ` (${monthLabel(payload.current_month)})` : ''}`, numeric: true, render: balanceCell },
    {
      key: 'actions', card: 'actions', header: 'Actions',
      render: row => <div className="attendance-team__actions">
        <Button size="sm" variant="ghost" onClick={() => setDialog({ kind: 'history', member: row })}>History</Button>
        {row.status === 'active' && <Button size="sm" onClick={() => setDialog({ kind: 'edit', member: row })}>Edit</Button>}
        {row.lifecycle_status !== 'INACTIVE' && row.status === 'active'
          ? <Button size="sm" variant="danger" onClick={() => setDialog({ kind: 'offboard', member: row })}>Offboard</Button>
          : <Button size="sm" variant="primary" onClick={() => setDialog({ kind: 'reactivate', member: row })}>Reactivate</Button>}
      </div>,
    },
  ]

  return (
    <Card headingLevel={2}
      title="Team management"
      description="Who is on the team now. Former members keep their history and any balance still owed."
    >
      {/* The page's + Add, in the header before Search and the bell. */}
      <AddAction placement="header" label="Add member" onClick={() => setDialog({ kind: 'add' })} />
      <Tabs
        label="Show team members"
        size="sm"
        className="attendance-team__filter"
        value={filter}
        onChange={value => { setNotice(''); setFilter(value) }}
        tabs={FILTERS.map(value => ({ id: value, label: FILTER_LABELS[value], count: counts[value] }))}
      />
      {error && <Alert>{error}</Alert>}
      {notice && <Alert tone="success">{notice}</Alert>}
      {globalShutdown?.global_active && <Alert tone="warning">
        Attendance processing is shut down for everyone{globalShutdown.event?.occurred_at ? ` (since ${dayLabel(globalShutdown.event.occurred_at)})` : ''}.
        That pauses attendance only: it removes no one from the team, and nothing here changes it.
      </Alert>}
      {payload && counts.with_sign_in === 0 && <Alert tone="info">
        No team member has a sign-in, so attendance lists no handlers: the only account is the administrator’s.
        Use Edit to give an active member a sign-in.
      </Alert>}
      {payload?.balance_error && <Alert tone="warning">{payload.balance_error}</Alert>}
      <DataTable
        rows={members}
        loading={loading && !payload}
        loadingText="Loading team…"
        pageSizes={TEAM_PAGE_SIZES}
        tableId="attendance.team" pageLabel="Team members"
        stickyHeader
        rowKey={row => row.id}
        empty={filter === 'former' ? 'No former team members.' : filter === 'active' ? 'No active team members.' : 'No team members.'}
        columns={columns}
      />

      {dialog?.kind === 'add' && <AddMemberDialog onClose={() => setDialog(null)} onDone={finish} />}
      {dialog?.kind === 'edit' && <EditMemberDialog member={dialog.member} onClose={() => setDialog(null)} onDone={finish} />}
      {dialog?.kind === 'offboard' && <OffboardDialog member={dialog.member} onClose={() => setDialog(null)} onDone={finish} />}
      {dialog?.kind === 'reactivate' && <ReactivateDialog member={dialog.member} onClose={() => setDialog(null)} onDone={finish} />}
      {dialog?.kind === 'history' && <HistoryDialog member={dialog.member} onClose={() => setDialog(null)}
        onOpenAttendanceHistory={login => { setDialog(null); onOpenAttendanceHistory?.(login) }} />}
    </Card>
  )
}

function useSubmit(onDone) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const run = async (request, message) => {
    setBusy(true)
    setError('')
    try {
      const result = await request()
      await onDone(typeof message === 'function' ? message(result) : message)
    } catch (requestError) {
      setError(requestError.message)
    } finally {
      setBusy(false)
    }
  }
  return { busy, error, run }
}

function AddMemberDialog({ onClose, onDone }) {
  const [name, setName] = useState('')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const { busy, error, run } = useSubmit(onDone)
  const submit = event => {
    event.preventDefault()
    const body = { name }
    if (username.trim()) Object.assign(body, { username, password })
    run(() => send('/attendance/admin/team', 'POST', body), `${name.trim()} was added to the team.`)
  }
  return (
    <Dialog open title="Add team member" onClose={onClose} className="attendance-team__dialog"
      note="The name is how their earnings are recorded, so it cannot be changed later. A name already on the team, active or former, is refused: reactivate them instead."
    >
      <form onSubmit={submit} className="attendance-team__form">
        <Field label="Name"><Input value={name} onChange={event => setName(event.target.value)} maxLength={120} required autoComplete="off" /></Field>
        <FormRow columns="1fr 1fr">
          <Field label="Sign-in username (optional)"><Input value={username} onChange={event => setUsername(event.target.value)} maxLength={80} autoComplete="off" /></Field>
          <Field label="Password"><Input type="password" value={password} onChange={event => setPassword(event.target.value)} minLength={8} required={Boolean(username.trim())} disabled={!username.trim()} autoComplete="new-password" /></Field>
        </FormRow>
        {error && <Alert>{error}</Alert>}
        <div className="ui-dialog__actions">
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" loading={busy} disabled={!name.trim()}>Add member</Button>
        </div>
      </form>
    </Dialog>
  )
}

function EditMemberDialog({ member, onClose, onDone }) {
  const login = member.logins?.[0]
  const [username, setUsername] = useState(login?.username || '')
  const [password, setPassword] = useState('')
  const { busy, error, run } = useSubmit(onDone)
  const submit = event => {
    event.preventDefault()
    const body = {}
    if (username.trim() && username.trim() !== login?.username) body.username = username.trim()
    if (password) body.password = password
    run(() => send(`/attendance/admin/team/${encodeURIComponent(member.id)}`, 'PATCH', body), `${member.name} was updated.`)
  }
  return (
    <Dialog open title={`Edit ${member.name}`} onClose={onClose} className="attendance-team__dialog"
      note="Role and permissions are unchanged here. The name stays: it is the key their earnings are recorded under."
    >
      <form onSubmit={submit} className="attendance-team__form">
        <Field label={login ? 'Sign-in username' : 'New sign-in username'}>
          <Input value={username} onChange={event => setUsername(event.target.value)} maxLength={80} autoComplete="off" required={!login} />
        </Field>
        <Field label={login ? 'New password (leave blank to keep)' : 'Password'}>
          <Input type="password" value={password} onChange={event => setPassword(event.target.value)} minLength={8} required={!login} autoComplete="new-password" />
        </Field>
        {error && <Alert>{error}</Alert>}
        <div className="ui-dialog__actions">
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" loading={busy}>{login ? 'Save' : 'Create sign-in'}</Button>
        </div>
      </form>
    </Dialog>
  )
}

function OffboardDialog({ member, onClose, onDone }) {
  const [lastDay, setLastDay] = useState('')
  const [endSignIn, setEndSignIn] = useState(true)
  const [note, setNote] = useState('')
  const [confirmName, setConfirmName] = useState('')
  const { busy, error, run } = useSubmit(onDone)
  const fromMonth = leavingMonth(lastDay)
  const confirmed = confirmName.trim().toLowerCase() === member.name.trim().toLowerCase()
  const balance = member.balance?.net_payable
  const submit = event => {
    event.preventDefault()
    run(
      () => send(`/attendance/admin/team/${encodeURIComponent(member.id)}/offboard`, 'POST', {
        last_working_date: lastDay, end_sign_in: endSignIn, note, confirm_name: confirmName,
      }),
      `${member.name} is now a former member from ${monthLabel(fromMonth)}. Their history and balance are unchanged.`,
    )
  }
  return (
    <Dialog open title={`Offboard ${member.name}`} onClose={onClose} className="attendance-team__dialog">
      <form onSubmit={submit} className="attendance-team__form">
        <Field label="Confirmed last working day">
          <Input type="date" value={lastDay} onChange={event => setLastDay(event.target.value)} required />
        </Field>
        {fromMonth && <p className="attendance-team__explain">
          From <strong>{monthLabel(fromMonth)}</strong> they leave the current team, attendance and the list for new work.
          Every month up to then keeps their records in every view.
        </p>}
        <ul className="attendance-team__kept" aria-label="Kept unchanged">
          <li>Candidates, payments, expenses, salary record and attendance history: unchanged, nothing recalculated</li>
          <li>Payable balance: {balance == null ? 'still shown in Earnings' : balance > 0 ? `${money.format(balance)} still owed and still shown` : balance < 0 ? `${money.format(-balance)} still to recover` : 'settled'}</li>
          {member.salary && !member.salary.active_until && <li>Their salary record has no end month: review it in Earnings. Offboarding does not change it.</li>}
        </ul>
        {member.logins?.length > 0 && <label className="attendance-team__check">
          <input type="checkbox" checked={endSignIn} onChange={event => setEndSignIn(event.target.checked)} />
          {' '}Switch off sign-in now ({member.logins.map(login => login.username).join(', ')}). The account is kept, not deleted.
        </label>}
        <Field label="Note (optional)"><Input value={note} onChange={event => setNote(event.target.value)} maxLength={500} /></Field>
        <Field label={`Type ${member.name} to confirm`}>
          <Input value={confirmName} onChange={event => setConfirmName(event.target.value)} autoComplete="off" />
        </Field>
        {error && <Alert>{error}</Alert>}
        <div className="ui-dialog__actions">
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant="danger" type="submit" loading={busy} disabled={!lastDay || !confirmed}>Offboard</Button>
        </div>
      </form>
    </Dialog>
  )
}

function ReactivateDialog({ member, onClose, onDone }) {
  const [restoreSignIn, setRestoreSignIn] = useState(false)
  const [note, setNote] = useState('')
  const [confirmName, setConfirmName] = useState('')
  const { busy, error, run } = useSubmit(onDone)
  const confirmed = confirmName.trim().toLowerCase() === member.name.trim().toLowerCase()
  const submit = event => {
    event.preventDefault()
    run(
      () => send(`/attendance/admin/team/${encodeURIComponent(member.id)}/reactivate`, 'POST', {
        restore_sign_in: restoreSignIn, note, confirm_name: confirmName,
      }),
      `${member.name} is an active member again.`,
    )
  }
  return (
    <Dialog open title={`Reactivate ${member.name}`} onClose={onClose} className="attendance-team__dialog"
      note="Reactivating changes no earlier record. The previous leaving date stays in their history."
    >
      <form onSubmit={submit} className="attendance-team__form">
        {member.logins?.some(login => !login.sign_in_enabled) && <label className="attendance-team__check">
          <input type="checkbox" checked={restoreSignIn} onChange={event => setRestoreSignIn(event.target.checked)} />
          {' '}Switch sign-in back on ({member.logins.map(login => login.username).join(', ')})
        </label>}
        <Field label="Note (optional)"><Input value={note} onChange={event => setNote(event.target.value)} maxLength={500} /></Field>
        <Field label={`Type ${member.name} to confirm`}>
          <Input value={confirmName} onChange={event => setConfirmName(event.target.value)} autoComplete="off" />
        </Field>
        {error && <Alert>{error}</Alert>}
        <div className="ui-dialog__actions">
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" loading={busy} disabled={!confirmed}>Reactivate</Button>
        </div>
      </form>
    </Dialog>
  )
}

function HistoryDialog({ member, onClose, onOpenAttendanceHistory }) {
  const [events, setEvents] = useState(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let live = true
    fetch(`${API}/attendance/admin/team/audit?member_id=${encodeURIComponent(member.id)}`, { credentials: 'include' })
      .then(json)
      .then(result => { if (live) setEvents(result.events || []) })
      .catch(requestError => { if (live) setError(requestError.message) })
    return () => { live = false }
  }, [member.id])
  const lifecycle = useMemo(() => [...(member.lifecycle_history || [])].reverse(), [member.lifecycle_history])
  const after = member.salary?.after_leaving
  return (
    <Dialog open title={`${member.name}: history`} onClose={onClose} className="attendance-team__dialog">
      <List>
        <ListRow title="Status" meta={<>{statusBadge(member)}{member.last_working_date ? ` Last working day ${dayLabel(member.last_working_date)}.` : ''}</>} />
        <ListRow title="Payable balance" meta={balanceCell(member)} />
        {member.salary && <ListRow title="Salary record"
          meta={`${money.format(member.salary.monthly_salary)} a month from ${monthLabel(member.salary.active_from)}${member.salary.active_until ? ` to ${monthLabel(member.salary.active_until)}` : ', no end month'}`} />}
        {after && <ListRow title="Salary counted after leaving"
          meta={`${after.months} month(s), ${money.format(after.amount)} (${monthLabel(after.from_month)}–${monthLabel(after.through_month)}). Review in Earnings; nothing here changes it.`} />}
        {(member.logins || []).map(login => <ListRow key={login.account_id}
          title={`Sign-in ${login.username}`}
          meta={login.sign_in_enabled ? 'Enabled' : `Off since ${dayLabel(login.disabled_at)}`}
          actions={<Button size="sm" variant="ghost" onClick={() => onOpenAttendanceHistory(login)}>Attendance history</Button>} />)}
      </List>
      <h3 className="attendance-team__subhead">Status changes</h3>
      <List>
        {lifecycle.map((entry, index) => <ListRow key={`${entry.at}-${index}`}
          title={`${entry.to_status === 'INACTIVE' ? `Left from ${monthLabel(entry.effective_month)}` : 'Active'}${entry.last_working_date ? ` · last day ${dayLabel(entry.last_working_date)}` : ''}`}
          meta={`${dayLabel(entry.at)} by ${entry.by}${entry.note ? ` · ${entry.note}` : ''}`} />)}
        {lifecycle.length === 0 && <EmptyState>No status changes recorded.</EmptyState>}
      </List>
      <h3 className="attendance-team__subhead">Team management log</h3>
      {error && <Alert>{error}</Alert>}
      <List>
        {(events || []).map(event => <ListRow key={event.id}
          title={`${event.action.toLowerCase()}${event.last_working_date ? ` · last day ${dayLabel(event.last_working_date)}` : ''}`}
          meta={`${dayLabel(event.at)} by ${event.actor}${event.note ? ` · ${event.note}` : ''}`} />)}
        {events && events.length === 0 && <EmptyState>No team management changes yet.</EmptyState>}
      </List>
    </Dialog>
  )
}

export default TeamManagement
