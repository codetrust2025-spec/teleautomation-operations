import { useChoicePreference } from '../hooks/useOperatorPreference.js'
import { FilterDisclosure } from "./ui/FilterDisclosure.jsx";
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useConfirm } from '../context/ConfirmContext.jsx'
import { useDialogA11y } from '../hooks/useDialogA11y.js'
import { useAuth } from '../context/AuthContext.jsx'
import { formatIstDateTime } from '../utils/istTime.js'
import { DataRoomAccountsTab } from './DataRoomAccountsTab.jsx'
import { DataRoomPromptsTab } from './DataRoomPromptsTab.jsx'
import { DataRoomLinksTab } from './DataRoomLinksTab.jsx'
import { DataRoomOffersTab } from './DataRoomOffersTab.jsx'
import { DataRoomDaybreakTab } from './DataRoomDaybreakTab.jsx'
import { OPERATIONS_PUBLIC_URL } from '../config.js'
import { useRowEdit, ROW_EDIT_CLASS } from '../utils/rowEdit.js'
import { ResetFilters, useFilterReset } from './ui/ResetFilters.jsx'
import { ContactActions } from './ui/ContactActions.jsx'
import { useMobilePage } from './mobile/MobilePage.jsx'
import { PHONE_QUERY, useMediaQuery } from '../utils/useMediaQuery.js'
import { AddAction } from './ui/AddAction.jsx'

const API_BASE =
  typeof window !== 'undefined' && window.location.port === '3000'
    ? ''
    : typeof window !== 'undefined'
      ? `${window.location.protocol}//${window.location.host}`
      : ''

const TYPE_LABELS = {
  support_provider: 'Support provider',
  vendor_candidates: 'Vendor / candidates',
  partnership: 'Partnership',
  recruitment: 'Recruitment / dev',
  referral: 'Referral',
  other: 'Other',
}

const STATUS_LABELS = {
  new: 'New',
  reviewing: 'Reviewing',
  aligned: 'Aligned',
  on_hold: 'On hold',
  closed: 'Closed',
  not_relevant: 'Not relevant',
}

const EMPTY_FORM = {
  opportunity_type: 'partnership',
  status: 'new',
  name: '',
  phone: '',
  whatsapp: '',
  email: '',
  preferred_contact: 'whatsapp',
  username: '',
  account_id: '',
  tech_stack: '',
  volume_hint: '',
  summary: '',
  notes: '',
  inbox_ref: '',
}

/**
 * How to reach a contact: Call, WhatsApp and Email, the shared ContactActions
 * (15 Dec 2026). WhatsApp uses its own number when one is recorded.
 */
function ContactReach({ row }) {
  const hasContact = Boolean(String(row.phone || '').trim() || String(row.whatsapp || '').trim() || String(row.email || '').trim())
  if (hasContact) {
    return (
      <div className="dr-contact">
        <ContactActions phone={row.phone} whatsapp={row.whatsapp} email={row.email} name={row.name || row.username} />
      </div>
    )
  }
  return (
    <span className="dr-needs-contact" title="Capture WhatsApp, phone, or email — not Telegram">
      Add contact details
    </span>
  )
}

function fmtWhen(iso) {
  return formatIstDateTime(iso)
}

// The table of dashboard logins and service accounts copies a login's details
// with this; it lives in its own module and is re-exported for its tests.
export { formatCredentialBlock } from './dataRoomCredentialBlock.js'

// Logins and Accounts were two tabs of credentials; since 20 Oct they are one
// tab and one table, narrowed by an Account type filter (DataRoomAccountsTab).
const DATA_ROOM_TABS = [
  { id: 'access', label: 'Credentials', adminOnly: true },
  { id: 'partners', label: 'Opportunities', adminOnly: false },
  { id: 'prompts', label: 'Prompts', adminOnly: true },
  { id: 'links', label: 'Key Links', adminOnly: true },
  { id: 'offers', label: 'Offers', adminOnly: true },
  // Where the Naukri accounts stand in Daybreak (28 Oct). Only the admin moves logins to another computer.
  { id: 'daybreak', label: 'Daybreak', adminOnly: true, ownerOnly: true },
]

export function DataRoomPanel() {
  const { confirm } = useConfirm()
  const { role } = useAuth()
  const isAdmin = role !== 'handler'
  const [rows, setRows] = useState([])
  const [stats, setStats] = useState(null)
  const [credentials, setCredentials] = useState(null)
  const [credsLoading, setCredsLoading] = useState(false)
  const [credsError, setCredsError] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [statusFilter, setStatusFilter] = useChoicePreference('data-room.opportunities.status', '', ['', ...Object.keys(STATUS_LABELS)])
  const [typeFilter, setTypeFilter] = useChoicePreference('data-room.opportunities.type', '', ['', ...Object.keys(TYPE_LABELS)])
  const [search, setSearch] = useState('')
  // Reset Filters (shared) on Opportunities: search, status and type back to all.
  const partnerReset = useFilterReset([
    { value: search, initial: '', set: setSearch },
    { value: statusFilter, initial: '', set: setStatusFilter },
    { value: typeFilter, initial: '', set: setTypeFilter },
  ])
  const [editor, setEditor] = useState(null)
  const [saving, setSaving] = useState(false)
  const [mutationError, setMutationError] = useState('')
  const closeEditor = useCallback(() => { setEditor(null); setMutationError('') }, [])
  const editorDialogRef = useDialogA11y(Boolean(editor), closeEditor)
  const [activeTab, setActiveTab] = useChoicePreference('data-room.tab', isAdmin ? 'access' : 'partners', DATA_ROOM_TABS.filter(tab => !tab.adminOnly || isAdmin).map(tab => tab.id))

  const visibleTabs = useMemo(
    () => DATA_ROOM_TABS.filter(tab => (isAdmin || !tab.adminOnly) && (!tab.ownerOnly || role === 'admin')),
    [isAdmin, role],
  )
  // Phones: the header's search action (SearchAction) searches the tab on
  // screen. Opportunities' search is this panel's; Access and Daybreak offer
  // their own, and a tab with none (Links, Offers, Prompts) shows no icon.
  useMobilePage({
    search: activeTab === 'partners'
      ? { value: search, onChange: setSearch, placeholder: 'Search opportunities', label: 'Search opportunities' }
      : null,
  })
  const phone = useMediaQuery(PHONE_QUERY)

  const tabCounts = useMemo(() => {
    const accounts = credentials?.service_accounts || []
    const prompts = credentials?.prompts || []
    const resources = credentials?.resources || []
    const offers = credentials?.offer_letters || []
    const logins = (credentials?.handlers?.length || 0) + (credentials?.admin ? 1 : 0)
    return {
      access: logins + accounts.length,
      logins,
      partners: stats?.total ?? rows.length,
      accounts: accounts.length,
      prompts: prompts.length,
      links: resources.length,
      offers: offers.length,
      daybreak: accounts.filter(row => row.service === 'Naukri').length,
    }
  }, [credentials, stats, rows.length])

  useEffect(() => {
    if (!isAdmin) {
      setActiveTab('partners')
      return
    }
    if (!visibleTabs.some(tab => tab.id === activeTab)) {
      setActiveTab(visibleTabs[0]?.id || 'partners')
    }
  }, [isAdmin, activeTab, visibleTabs])

  // On a phone the tabs are one row that scrolls sideways: keep the open one in view.
  const tabsRef = useRef(null)
  useEffect(() => {
    tabsRef.current?.querySelector('.dr-tab--active')?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
  }, [activeTab])

  const loadCredentials = useCallback(async () => {
    if (!isAdmin) {
      setCredentials(null)
      return
    }
    setCredsLoading(true)
    setCredsError('')
    try {
      const res = await fetch(`${API_BASE}/data-room/credentials`, { credentials: 'include' })
      const data = await res.json()
      if (res.ok === false || data.status !== 'ok' || !data.credentials) {
        throw new Error(data.detail || data.message || 'Could not load Data Room records.')
      }
      setCredentials(data.credentials)
    } catch (error) {
      setCredsError(error.message || 'Could not load Data Room records.')
    } finally {
      setCredsLoading(false)
    }
  }, [isAdmin])

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const q = new URLSearchParams()
      if (statusFilter) q.set('status', statusFilter)
      if (typeFilter) q.set('opportunity_type', typeFilter)
      if (search.trim()) q.set('query', search.trim())
      const suffix = q.toString() ? `?${q}` : ''
      const partnersRes = await fetch(`${API_BASE}/data-room${suffix}`, { credentials: 'include' })
      const data = await partnersRes.json()
      if (data.status !== 'ok') {
        throw new Error(data.message || 'Failed to load data room')
      }
      setRows(data.opportunities || [])
      setStats(data.stats || null)
    } catch (e) {
      setError(e.message || String(e))
    } finally {
      setLoading(false)
    }
  }, [statusFilter, typeFilter, search])

  useEffect(() => { load() }, [load])
  useEffect(() => { loadCredentials() }, [loadCredentials])

  const openNew = () => setEditor({ mode: 'create', form: { ...EMPTY_FORM } })

  const openEdit = (row) => {
    setEditor({
      mode: 'edit',
      id: row.id,
      row,
      form: {
        opportunity_type: row.opportunity_type || 'other',
        status: row.status || 'new',
        name: row.name || '',
        phone: row.phone || '',
        whatsapp: row.whatsapp || '',
        email: row.email || '',
        preferred_contact: row.preferred_contact || 'whatsapp',
        username: row.username || '',
        account_id: row.account_id || '',
        tech_stack: row.tech_stack || '',
        volume_hint: row.volume_hint || '',
        summary: row.summary || '',
        notes: row.notes || '',
        inbox_ref: row.inbox_ref || row.linked_crm_key || '',
      },
    })
  }

  const saveEditor = async () => {
    if (!editor || saving) return
    setSaving(true)
    setMutationError('')
    try {
      const creating = editor.mode === 'create'
      const url = creating ? `${API_BASE}/data-room` : `${API_BASE}/data-room/${editor.id}`
      const response = await fetch(url, {
        method: creating ? 'POST' : 'PATCH',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(editor.form),
      })
      const data = await response.json()
      if (response.ok === false || data.status !== 'ok') {
        throw new Error(data.detail || data.message || 'Save failed')
      }
      closeEditor()
      load()
    } catch (error) {
      setMutationError(error.message || 'Save failed')
    } finally {
      setSaving(false)
    }
  }

  const rowProps = useRowEdit(openEdit)

  const removeRow = async (row) => {
    if (saving) return false
    const ok = await confirm({
      title: 'Remove opportunity?',
      message: `Delete "${row.name || row.summary || row.id}" from the data room?`,
      confirmLabel: 'Delete',
      variant: 'danger',
    })
    if (!ok) return false
    setSaving(true)
    setMutationError('')
    try {
      const response = await fetch(`${API_BASE}/data-room/${row.id}`, {
        method: 'DELETE',
        credentials: 'include',
      })
      const data = await response.json()
      if (response.ok === false || data.status !== 'ok') {
        throw new Error(data.detail || data.message || 'Delete failed')
      }
      load()
      return true
    } catch (error) {
      setMutationError(error.message || 'Delete failed')
      return false
    } finally {
      setSaving(false)
    }
  }

  const statCards = useMemo(() => {
    const total = stats?.total ?? rows.length
    const byStatus = stats?.by_status || {}
    const needsContact = stats?.needs_contact ?? rows.filter((r) => !r.contact_complete).length
    return [
      { label: 'Total leads', value: total },
      { label: 'New', value: byStatus.new || 0 },
      { label: 'Needs contact', value: needsContact },
      { label: 'Aligned', value: byStatus.aligned || 0 },
    ]
  }, [stats, rows.length])

  return (
    <div className="cand-page dr-page">
      {/* No page header: the shell header already names the page. Each tab
          carries its own title and actions, Add opportunity included. */}
      <nav className="dr-tabs" aria-label="Data room sections" ref={tabsRef}>
        {visibleTabs.map(tab => (
          <button
            key={tab.id}
            type="button"
            className={`dr-tab${activeTab === tab.id ? ' dr-tab--active' : ''}`}
            aria-current={activeTab === tab.id ? 'page' : undefined}
            onClick={() => setActiveTab(tab.id)}
          >
            <span className="dr-tab-label">{tab.label}</span>
            <span className="dr-tab-count">{tabCounts[tab.id] ?? 0}</span>
          </button>
        ))}
      </nav>

      {error && <div className="dr-error dr-page-error" role="alert">{error}{' '}<button type="button" className="cand-btn" onClick={load}>Retry</button></div>}

      {/* Every credential in one table, each row by its own kind: the
          dashboard's logins (hashed, nothing to reveal) and the service
          accounts (encrypted, revealed one at a time on request). */}
      {activeTab !== 'partners' && activeTab !== 'daybreak' && credsError && (
        <div role="alert" className="dr-error">
          {credsError}{' '}
          <button type="button" className="cand-btn" onClick={loadCredentials}>Retry</button>
        </div>
      )}
      {activeTab === 'access' && (credentials ? (
        <DataRoomAccountsTab
          accounts={credentials.service_accounts || []}
          logins={{ admin: credentials.admin || null, handlers: credentials.handlers || [] }}
          site={credentials.site_url || OPERATIONS_PUBLIC_URL}
          vpsHost={credentials.vps_host || ''}
          onReload={loadCredentials}
          canExport={role === 'admin'}
        />
      ) : credsLoading && <p className="dr-muted">Loading accounts…</p>)}

      {activeTab === 'prompts' && credentials && (
        <DataRoomPromptsTab prompts={credentials.prompts || []} onReload={loadCredentials} />
      )}

      {activeTab === 'links' && credentials && (
        <DataRoomLinksTab resources={credentials.resources || []} onReload={loadCredentials} />
      )}

      {activeTab === 'offers' && credentials && (
        <DataRoomOffersTab offers={credentials.offer_letters || []} onReload={loadCredentials} />
      )}

      {activeTab === 'daybreak' && <DataRoomDaybreakTab canOpenDaybreak={role === 'admin'} />}

      {activeTab === 'partners' && (
      <section className="dr-section dr-partners-section dr-section--active" aria-labelledby="dr-partners-title">
        <div className="dr-tab-header">
          <div>
            <h2 id="dr-partners-title" className="dr-section-title">Operations opportunities</h2>
          </div>
          <AddAction label="Add opportunity" iconSize={14} onClick={openNew} />
        </div>

      <div className="cand-stats">
        {statCards.map((c) => (
          <div key={c.label} className="cand-stat-card">
            <div className="cand-stat-label">{c.label}</div>
            <div className="cand-stat-value">{c.value}</div>
          </div>
        ))}
      </div>

      <div className="dr-filters cand-toolbar">
        {!phone && <input
          type="search"
          className="cand-input"
          placeholder="Search name, tech, notes…"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />}
        <FilterDisclosure count={partnerReset.count}>
        <select
          className="cand-select"
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          aria-label="Filter by status"
        >
          <option value="">All statuses</option>
          {Object.entries(STATUS_LABELS).map(([k, v]) => (
            <option key={k} value={k}>{v}</option>
          ))}
        </select>
        <select
          className="cand-select"
          value={typeFilter}
          onChange={(e) => setTypeFilter(e.target.value)}
          aria-label="Filter by type"
        >
          <option value="">All types</option>
          {Object.entries(TYPE_LABELS).map(([k, v]) => (
            <option key={k} value={k}>{v}</option>
          ))}
        </select>
        <ResetFilters filters={partnerReset} className="cand-btn dr-reset" iconSize={14} />
        </FilterDisclosure>
      </div>

      {loading && activeTab === 'partners' && <p className="dr-muted">Loading…</p>}

      <div className="cand-table-wrap">
        <table className="cand-table dr-table m-record-table">
          <thead>
            <tr>
              <th>Type</th>
              <th>Name</th>
              <th>Reach (phone / WhatsApp / email)</th>
              <th>Tech & offer</th>
              <th>Status</th>
              <th>Last contact</th>
              <th>Summary</th>
            </tr>
          </thead>
          <tbody>
            {!loading && !error && rows.length === 0 && (
              <tr>
                <td colSpan={7} className="dr-empty">
                  No opportunities yet. Partner DMs are captured automatically when Karthik detects vendor or support-provider threads.
                </td>
              </tr>
            )}
            {rows.map((row) => (
              <tr key={row.id} className={ROW_EDIT_CLASS} {...rowProps(row, row.name || row.summary || row.id)}>
                <td data-label="Type">
                  <span className={`dr-badge dr-badge--${row.opportunity_type}`}>
                    {TYPE_LABELS[row.opportunity_type] || row.opportunity_type}
                  </span>
                </td>
                <td data-label="Name" data-card="title">
                  <strong>{row.name || '—'}</strong>
                  {row.username && <div className="dr-muted">@{row.username}</div>}
                </td>
                <td data-label="Reach">
                  <ContactReach row={row} />
                </td>
                <td data-label="Tech & offer">
                  <div>{row.tech_stack || '—'}</div>
                  {row.volume_hint && (
                    <div className="dr-muted dr-route">{row.volume_hint}</div>
                  )}
                </td>
                <td data-label="Status" data-card="status">
                  <span className={`dr-status dr-status--${row.status}`}>
                    {STATUS_LABELS[row.status] || row.status}
                  </span>
                </td>
                <td data-label="Last contact" data-card="when">{fmtWhen(row.last_contact_at)}</td>
                <td
                  data-label="Summary"
                  className="dr-summary"
                  title={row.opportunity_type === 'dashboard_login' ? (row.notes || '') : (row.source_snippet || '')}
                >
                  {row.summary || row.source_snippet?.slice(0, 80) || '—'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      </section>
      )}

      {editor && (
        <div className="dr-modal-backdrop" role="presentation" onClick={closeEditor}>
          <div
            className="dr-modal cand-card"
            ref={editorDialogRef}
            role="dialog"
            aria-modal="true"
            aria-labelledby="dr-modal-title"
            onClick={(e) => e.stopPropagation()}
          >
            <h2 id="dr-modal-title" className="cand-title">
              {editor.mode === 'create' ? 'Add opportunity' : 'Edit opportunity'}
            </h2>
            <div className="dr-form-grid">
              <label>
                Type
                <select
                  className="cand-select"
                  value={editor.form.opportunity_type}
                  onChange={(e) => setEditor((s) => ({ ...s, form: { ...s.form, opportunity_type: e.target.value } }))}
                >
                  {Object.entries(TYPE_LABELS).map(([k, v]) => (
                    <option key={k} value={k}>{v}</option>
                  ))}
                </select>
              </label>
              <label>
                Status
                <select
                  className="cand-select"
                  value={editor.form.status}
                  onChange={(e) => setEditor((s) => ({ ...s, form: { ...s.form, status: e.target.value } }))}
                >
                  {Object.entries(STATUS_LABELS).map(([k, v]) => (
                    <option key={k} value={k}>{v}</option>
                  ))}
                </select>
              </label>
              <label>
                Name
                <input
                  className="cand-input"
                  value={editor.form.name}
                  onChange={(e) => setEditor((s) => ({ ...s, form: { ...s.form, name: e.target.value } }))}
                />
              </label>
              <label>
                Phone (primary contact)
                <input
                  className="cand-input"
                  type="tel"
                  placeholder="+91 98765 43210"
                  value={editor.form.phone}
                  onChange={(e) => setEditor((s) => ({ ...s, form: { ...s.form, phone: e.target.value } }))}
                />
              </label>
              <label>
                WhatsApp (10-digit or +91)
                <input
                  className="cand-input"
                  type="tel"
                  placeholder="9876543210"
                  value={editor.form.whatsapp}
                  onChange={(e) => setEditor((s) => ({ ...s, form: { ...s.form, whatsapp: e.target.value } }))}
                />
              </label>
              <label>
                Email
                <input
                  className="cand-input"
                  type="email"
                  placeholder="partner@example.com"
                  value={editor.form.email}
                  onChange={(e) => setEditor((s) => ({ ...s, form: { ...s.form, email: e.target.value } }))}
                />
              </label>
              <label>
                Preferred contact
                <select
                  className="cand-select"
                  value={editor.form.preferred_contact}
                  onChange={(e) => setEditor((s) => ({ ...s, form: { ...s.form, preferred_contact: e.target.value } }))}
                >
                  <option value="whatsapp">WhatsApp</option>
                  <option value="phone">Phone call</option>
                  <option value="email">Email</option>
                </select>
              </label>
              <label>
                Telegram @username (optional)
                <input
                  className="cand-input"
                  value={editor.form.username}
                  onChange={(e) => setEditor((s) => ({ ...s, form: { ...s.form, username: e.target.value } }))}
                />
              </label>
              <label>
                Tech stack
                <input
                  className="cand-input"
                  value={editor.form.tech_stack}
                  onChange={(e) => setEditor((s) => ({ ...s, form: { ...s.form, tech_stack: e.target.value } }))}
                />
              </label>
              <label>
                Volume hint
                <input
                  className="cand-input"
                  value={editor.form.volume_hint}
                  onChange={(e) => setEditor((s) => ({ ...s, form: { ...s.form, volume_hint: e.target.value } }))}
                />
              </label>
              <label className="dr-form-full">
                Summary
                <textarea
                  className="cand-input"
                  rows={2}
                  value={editor.form.summary}
                  onChange={(e) => setEditor((s) => ({ ...s, form: { ...s.form, summary: e.target.value } }))}
                />
              </label>
              <label className="dr-form-full dr-form-internal">
                Inbox reference (internal only — not for contacting partner)
                <input
                  className="cand-input"
                  value={editor.form.inbox_ref}
                  readOnly
                  title="Links to CRM inbox thread; add phone/WhatsApp/email above for real contact"
                />
              </label>
              <label className="dr-form-full">
                Notes
                <textarea
                  className="cand-input"
                  rows={4}
                  value={editor.form.notes}
                  onChange={(e) => setEditor((s) => ({ ...s, form: { ...s.form, notes: e.target.value } }))}
                />
              </label>
            </div>
            <div className="dr-modal-actions">
              {editor.mode === 'edit' && editor.row && <button type="button" className="cand-btn cand-btn--ghost row-modal__delete" disabled={saving} onClick={async () => { if (await removeRow(editor.row)) closeEditor() }}>Delete</button>}
              <button type="button" className="cand-btn" onClick={closeEditor}>Cancel</button>
              {mutationError && <p className="dr-error" role="alert">{mutationError}</p>}
              <button type="button" className="cand-btn cand-btn--primary" onClick={saveEditor} disabled={saving}>Save</button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
