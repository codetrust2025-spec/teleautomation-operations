import React, { useEffect, useMemo, useState } from 'react'
import {
  designationGroups,
  saveClassification,
  stackOptions,
  statusLabel,
  suggestDesignation,
  verifyClassification,
} from './designationsApi.js'
import './designations.css'

const EVIDENCE_OPTIONS = [
  { value: 'resume', label: 'Read from the resume' },
  { value: 'review', label: 'Reviewed (interview / call)' },
  { value: 'resume_filename', label: 'Resume file name only' },
]

function initialDraft(item, taxonomy) {
  const designation = (taxonomy?.designations || []).find((d) => d.id === item?.designation_id)
  return {
    designation_id: item?.designation_id || 'unclassified',
    stack_id: item?.technology_stack_id || designation?.default_stack || 'not_recorded',
    secondary_skills: (item?.secondary_skills || []).join(', '),
    status: item?.classification_status || 'provisional',
    basis: item?.designation_basis || 'experience',
    evidence_source: 'resume',
    resume_id: item?.active_resume_id || '',
    note: item?.classification_note || '',
    apply_to_duplicates: false,
  }
}

/**
 * Record a candidate's designation, technology stack, secondary skills and
 * verification status. Writes the classification only: the candidate's own
 * Technology value, bookings and payments are not touched.
 */
export function ClassificationEditor({ item, taxonomy, canEdit, onSaved }) {
  const [draft, setDraft] = useState(() => initialDraft(item, taxonomy))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  useEffect(() => { setDraft(initialDraft(item, taxonomy)) }, [item, taxonomy])

  const designations = taxonomy?.designations || []
  const chosen = designations.find((d) => d.id === draft.designation_id)
  const specific = Boolean(chosen?.specific)
  const groups = useMemo(() => designationGroups(taxonomy), [taxonomy])
  const stacks = useMemo(() => stackOptions(taxonomy), [taxonomy])
  const duplicates = item?.duplicates || []
  // A stack saying "not recorded" stands in until a resume shows the stack; it is never verified.
  const placeholder = (id) => /not recorded/i.test(stacks.find((s) => s.value === id)?.label || 'not recorded')
  const draftPlaceholder = placeholder(draft.stack_id)

  if (!canEdit) {
    return (
      <p className="desig-editor__hint">
        Only an administrator can change or verify a classification.
      </p>
    )
  }

  const set = (key) => (event) => {
    const value = event.target.type === 'checkbox' ? event.target.checked : event.target.value
    setDraft((current) => {
      const next = { ...current, [key]: value }
      if (key === 'designation_id') {
        const found = designations.find((d) => d.id === value)
        if (found) next.stack_id = found.default_stack
        if (!found?.specific && next.status === 'verified') next.status = 'verification_required'
      }
      // A target role is what the candidate is aiming for: no resume verifies it.
      if (key === 'basis' && value === 'target' && next.status === 'verified') next.status = 'provisional'
      if ((key === 'stack_id' || key === 'designation_id') && next.status === 'verified'
        && /not recorded/i.test(stacks.find((s) => s.value === next.stack_id)?.label || 'not recorded')) next.status = 'provisional'
      return next
    })
  }

  async function run(action) {
    setBusy(true)
    setError('')
    setMessage('')
    try {
      const result = await action()
      setMessage(result?.also_applied_to?.length
        ? `Saved, and on ${result.also_applied_to.length} other record(s) of this person.`
        : 'Saved.')
      onSaved?.(result)
    } catch (e) {
      setError(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  const save = () => run(() => saveClassification(item.id, {
    designation_id: draft.designation_id,
    stack_id: draft.stack_id,
    secondary_skills: draft.secondary_skills,
    status: draft.status,
    basis: draft.basis,
    evidence_source: draft.status === 'verified' ? draft.evidence_source : 'review',
    resume_id: draft.resume_id || undefined,
    note: draft.note,
    apply_to_duplicates: draft.apply_to_duplicates,
  }))

  const verify = () => run(() => verifyClassification(item.id, { resume_id: draft.resume_id, note: draft.note }))

  const suggest = () => run(async () => {
    const result = await suggestDesignation(draft.secondary_skills)
    if (!result.designation_id) throw new Error('These skills do not point to one designation.')
    setDraft((current) => ({
      ...current,
      designation_id: result.designation_id,
      stack_id: result.stack_id || current.stack_id,
      status: current.status === 'verified' ? 'provisional' : current.status,
    }))
    return { suggestion: true }
  }).then(() => setMessage('Suggestion filled in; nothing is saved until you press Save.'))

  return (
    <div className="desig-editor" aria-label="Edit classification">
      <div className="desig-editor__grid">
        <label>
          Designation
          <select className="cand-input" value={draft.designation_id} onChange={set('designation_id')} aria-label="Designation">
            {groups.map((group) => (
              <optgroup key={group.family} label={group.family}>
                {group.items.map((d) => <option key={d.id} value={d.id}>{d.label}</option>)}
              </optgroup>
            ))}
          </select>
        </label>
        <label>
          Basis
          <select className="cand-input" value={draft.basis} onChange={set('basis')} aria-label="Designation basis">
            <option value="experience">Experience (the resume shows it)</option>
            <option value="target">Target role (aiming for it)</option>
          </select>
        </label>
        <label>
          Technology stack
          <select className="cand-input" value={draft.stack_id} onChange={set('stack_id')} aria-label="Technology stack">
            {stacks.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
          </select>
        </label>
        <label>
          Status
          <select className="cand-input" value={draft.status} onChange={set('status')} aria-label="Classification status">
            {(taxonomy?.statuses || []).map((s) => (
              <option key={s.id} value={s.id} disabled={s.id === 'verified' && (!specific || draft.basis === 'target' || draftPlaceholder)}>{s.label}</option>
            ))}
          </select>
        </label>
        {draft.status === 'verified' && (
          <label>
            Evidence
            <select className="cand-input" value={draft.evidence_source} onChange={set('evidence_source')} aria-label="Evidence">
              {EVIDENCE_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </label>
        )}
        {(item?.resumes || []).length > 0 && (
          <label>
            Resume read
            <select className="cand-input" value={draft.resume_id} onChange={set('resume_id')} aria-label="Resume read">
              <option value="">—</option>
              {item.resumes.map((r) => <option key={r.id} value={r.id}>{r.original_name || r.id}</option>)}
            </select>
          </label>
        )}
      </div>
      <label>
        Secondary skills (comma-separated)
        <input className="cand-input" value={draft.secondary_skills} onChange={set('secondary_skills')} aria-label="Secondary skills" />
      </label>
      <label>
        Note
        <input className="cand-input" value={draft.note} onChange={set('note')} aria-label="Classification note" maxLength={500} />
      </label>
      {duplicates.length > 0 && (
        <label className="cand-filter-check">
          <input type="checkbox" checked={draft.apply_to_duplicates} onChange={set('apply_to_duplicates')} />
          <span>Also record on this person&apos;s {duplicates.length} other record(s) (records stay separate)</span>
        </label>
      )}
      {specific && draftPlaceholder && draft.basis !== 'target' && (
        <p className="desig-editor__hint">
          Choose the stack the resume shows to verify: a stack that is not recorded is never verified.
        </p>
      )}
      {draft.basis === 'target' && (
        <p className="desig-editor__hint">
          A target role records what the candidate is aiming for. It is never verified and is shown as a target everywhere.
        </p>
      )}
      {!specific && (
        <p className="desig-editor__hint">
          {chosen?.label || 'This designation'} is not specific enough to verify. Choose the exact designation the resume supports.
        </p>
      )}
      <div className="desig-editor__actions">
        <button type="button" className="cand-btn cand-btn--primary cand-btn--sm" onClick={save} disabled={busy}>Save designation</button>
        {item?.classification_status !== 'verified' && item?.designation_specific && item?.designation_basis !== 'target'
          && !/not recorded/i.test(item?.technology_stack || 'not recorded') && (
          <button type="button" className="cand-btn cand-btn--ghost cand-btn--sm" onClick={verify} disabled={busy}
            title={`Confirm ${item.designation} from the resume`}>
            Verify as shown
          </button>
        )}
        <button type="button" className="cand-btn cand-btn--ghost cand-btn--sm" onClick={suggest} disabled={busy || !draft.secondary_skills.trim()}>
          Suggest from skills
        </button>
        <span className="desig-editor__hint">Now: {statusLabel(item?.classification_status)}</span>
        {error && <span className="desig-editor__error" role="alert">{error}</span>}
        {message && <span className="desig-editor__ok" role="status">{message}</span>}
      </div>
    </div>
  )
}
