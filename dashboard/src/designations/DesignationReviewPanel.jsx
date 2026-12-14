import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { ModalShell } from '../components/ui/ModalShell.jsx'
import { ClassificationBadge } from './ClassificationBadge.jsx'
import { ClassificationEditor } from './ClassificationEditor.jsx'
import { DesignationImport } from './DesignationImport.jsx'
import {
  STATUS_ORDER,
  designationExportUrl,
  fetchClassification,
  fetchReviewQueue,
  resumePreviewUrl,
  statusLabel,
  useDesignationTaxonomy,
} from './designationsApi.js'
import './designations.css'

function History({ candidateId }) {
  const [items, setItems] = useState(null)
  useEffect(() => {
    let live = true
    fetchClassification(candidateId)
      .then((data) => live && setItems(data.history || []))
      .catch(() => live && setItems([]))
    return () => { live = false }
  }, [candidateId])
  if (items === null) return <p className="desig-editor__hint">Loading history…</p>
  if (!items.length) return <p className="desig-editor__hint">No recorded changes yet: the designation shown is read from the Technology field.</p>
  return (
    <ul className="desig-history" aria-label="Classification history">
      {items.map((h) => (
        <li key={h.id}>
          {String(h.changed_at || '').slice(0, 16).replace('T', ' ')} · {h.changed_by} · {h.action}
          {h.after?.designation_id ? ` → ${h.after.designation_id} (${statusLabel(h.after.status)})` : ''}
        </li>
      ))}
    </ul>
  )
}

/**
 * The verification workflow: every record with its original Technology value,
 * the designation it shows and why, its resumes and its other records. An
 * administrator confirms or corrects each one; nothing is confirmed for them.
 */
export function DesignationReviewPanel({ open, onClose }) {
  const { taxonomy, canEdit, error: taxonomyError } = useDesignationTaxonomy()
  const [status, setStatus] = useState('all')
  const [designation, setDesignation] = useState('all')
  const [search, setSearch] = useState('')
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [expanded, setExpanded] = useState(null)

  const load = useCallback(async () => {
    setError('')
    try {
      setData(await fetchReviewQueue({ status, designation, search }))
    } catch (e) {
      setError(String(e.message || e))
    }
  }, [status, designation, search])

  useEffect(() => {
    if (!open) return undefined
    const timer = setTimeout(load, search ? 250 : 0)
    return () => clearTimeout(timer)
  }, [open, load, search])

  const designationChoices = useMemo(
    () => (taxonomy?.designations || []).map((d) => ({ value: d.id, label: d.label })),
    [taxonomy],
  )

  if (!open) return null
  const counts = data?.by_status || {}
  const items = data?.items || []

  return (
    <ModalShell
      title="Designations"
      subtitle={data ? `${data.records} records · ${items.length} shown` : 'Loading…'}
      onClose={onClose}
      className="desig-review"
      labelledBy="desig-review-title"
      actions={(
        <div className="cand-roster-header-actions">
          <a className="cand-btn cand-btn--ghost cand-btn--sm" href={designationExportUrl()} download>Download CSV</a>
          <button type="button" className="cand-roster-close" onClick={onClose} aria-label="Close">✕</button>
        </div>
      )}
    >
      <div className="desig-review__counts" role="group" aria-label="Filter by status">
        {['all', ...STATUS_ORDER].map((s) => (
          <button
            key={s}
            type="button"
            className={`desig-review__count${status === s ? ' desig-review__count--active' : ''}`}
            aria-pressed={status === s}
            onClick={() => setStatus(s)}
          >
            {s === 'all' ? `All ${data?.records ?? ''}` : `${statusLabel(s)} ${counts[s] ?? 0}`}
          </button>
        ))}
      </div>
      <div className="desig-review__toolbar">
        <input
          className="cand-input"
          type="search"
          placeholder="Search name, technology, designation…"
          aria-label="Search classifications"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <select className="cand-input" value={designation} onChange={(e) => setDesignation(e.target.value)} aria-label="Filter by designation">
          <option value="all">All designations</option>
          {designationChoices.map((d) => <option key={d.value} value={d.value}>{d.label}</option>)}
        </select>
      </div>
      {canEdit && (
        <div className="desig-review__toolbar">
          <DesignationImport onApplied={load} />
        </div>
      )}
      {(error || taxonomyError) && <p className="desig-review__error" role="alert">{error || taxonomyError}</p>}
      <div className="desig-review__list">
        {data && items.length === 0 && <p className="desig-review__empty">No records for these filters.</p>}
        {items.map((item) => (
          <article key={item.id} className="desig-review__item" aria-label={item.name}>
            <div className="desig-review__head">
              <span className="desig-review__name">{item.name || item.id}</span>
              <ClassificationBadge row={item} showStack />
            </div>
            <div className="desig-review__meta">
              <span>Technology as entered: <strong>{item.technology || '—'}</strong></span>
              {item.interview_role && <span>Interview role: {item.interview_role}</span>}
              {(item.secondary_skills || []).length > 0 && <span>Skills: {item.secondary_skills.join(', ')}</span>}
              <span>{item.stage || '—'} · {item.service_type === 'round_wise' ? 'Round-wise' : 'Profile'}</span>
              {item.classification_technology_changed && <span>Technology edited since this was recorded</span>}
              {item.resumes.length === 0 && <span>No resume on file</span>}
              {item.resumes.map((r) => (
                <a key={r.id} href={resumePreviewUrl(item.id, r.id)} target="_blank" rel="noopener noreferrer">
                  {r.original_name || 'Resume'}
                </a>
              ))}
              {item.duplicates.length > 0 && <span>{item.duplicates.length} other record(s) of this person</span>}
            </div>
            <div>
              <button
                type="button"
                className="cand-btn cand-btn--ghost cand-btn--sm"
                aria-expanded={expanded === item.id}
                onClick={() => setExpanded((current) => (current === item.id ? null : item.id))}
              >
                {expanded === item.id ? 'Close' : canEdit ? 'Review' : 'Details'}
              </button>
            </div>
            {expanded === item.id && (
              <>
                <ClassificationEditor item={item} taxonomy={taxonomy} canEdit={canEdit} onSaved={load} />
                <History candidateId={item.id} />
              </>
            )}
          </article>
        ))}
      </div>
    </ModalShell>
  )
}
