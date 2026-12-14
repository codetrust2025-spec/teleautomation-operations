import React, { useEffect, useState } from 'react'
import { ClassificationBadge } from './ClassificationBadge.jsx'
import { ClassificationEditor } from './ClassificationEditor.jsx'
import { DesignationSelect, SkillsPicker, StackSelect } from './DesignationPickers.jsx'
import { fetchClassification } from './designationsApi.js'
import './designations.css'

/** What Add / Edit candidate opens with: the classification the row shows. */
export function classificationDraft(row) {
  const id = row?.designation_id && row.designation_id !== 'unclassified' ? row.designation_id : ''
  return {
    designation_id: id,
    stack_id: id ? row?.technology_stack_id || '' : '',
    secondary_skills: Array.isArray(row?.secondary_skills) ? [...row.secondary_skills] : [],
  }
}

/**
 * Technical Designation in Add / Edit candidate: the one place a candidate's
 * role is chosen, from the designation master. The stack list follows the
 * designation; secondary skills are added one by one.
 *
 * What is chosen here is saved with the candidate as provisional. Verifying
 * stays an administrator's decision from the resume ("Review and verify"), and
 * a verified record is read-only to everyone else. The technology value
 * entered before the master existed is shown, never rewritten.
 */
export function CandidateDesignationField({
  candidateId,
  row,
  taxonomy,
  canEdit,
  value,
  onChange,
  onWantTaxonomy,
  invalid = false,
  warning = null,
}) {
  const [open, setOpen] = useState(false)
  const [item, setItem] = useState(null)
  const [error, setError] = useState('')
  const draft = value || classificationDraft(null)
  const locked = Boolean(candidateId && row?.classification_status === 'verified' && !canEdit)

  useEffect(() => {
    if (!open || !candidateId) return undefined
    let live = true
    fetchClassification(candidateId)
      .then((data) => live && setItem(data.classification))
      .catch((e) => live && setError(String(e.message || e)))
    return () => { live = false }
  }, [open, candidateId])

  const setDesignation = (id) => {
    const found = (taxonomy?.designations || []).find((d) => d.id === id)
    onChange({ ...draft, designation_id: id, stack_id: found?.default_stack || '' })
  }
  const asEntered = String(row?.technology ?? '').trim()
  const chosenLabel = (taxonomy?.designations || []).find((d) => d.id === draft.designation_id)?.label || ''
  const showAsEntered = Boolean(candidateId && asEntered && asEntered.toLowerCase() !== chosenLabel.toLowerCase())

  return (
    <div className="cand-designation-block">
      <div className="cand-designation-block__row">
        <div className="cand-field">
          <span className="cand-field-label">Technical Designation</span>
          <DesignationSelect
            taxonomy={taxonomy}
            value={draft.designation_id}
            onChange={setDesignation}
            onOpen={onWantTaxonomy}
            heldLabel={draft.designation_id && draft.designation_id === row?.designation_id ? row?.designation : ''}
            disabled={locked}
            invalid={invalid}
          />
          {warning}
        </div>
        <div className="cand-field">
          <span className="cand-field-label">Technology stack</span>
          <StackSelect
            taxonomy={taxonomy}
            designationId={draft.designation_id}
            value={draft.stack_id}
            onChange={(id) => onChange({ ...draft, stack_id: id })}
            onOpen={onWantTaxonomy}
            heldLabel={draft.stack_id && draft.stack_id === row?.technology_stack_id ? row?.technology_stack : ''}
            disabled={locked}
          />
        </div>
      </div>
      <div className="cand-field">
        <span className="cand-field-label">Secondary skills</span>
        <SkillsPicker
          taxonomy={taxonomy}
          value={draft.secondary_skills}
          onChange={(skills) => onChange({ ...draft, secondary_skills: skills })}
          onFocus={onWantTaxonomy}
          disabled={locked}
        />
      </div>
      <div className="cand-designation-block__meta">
        {candidateId && row?.designation_id && <ClassificationBadge row={row} />}
        {showAsEntered && <span data-testid="technology-as-entered">Technology as entered: {asEntered}</span>}
        {locked && <span>Verified from the resume: only an administrator can change it.</span>}
        {!locked && !candidateId && draft.designation_id && <span>Saved as provisional until verified from the resume.</span>}
        {candidateId && canEdit && (
          <button
            type="button"
            className="cand-btn cand-btn--ghost cand-btn--xs"
            aria-expanded={open}
            onClick={() => setOpen((v) => !v)}
          >
            {open ? 'Close review' : 'Review and verify'}
          </button>
        )}
      </div>
      {open && error && <span className="desig-editor__error" role="alert">{error}</span>}
      {open && item && (
        <ClassificationEditor
          item={item}
          taxonomy={taxonomy}
          canEdit={canEdit}
          onSaved={() => fetchClassification(candidateId).then((data) => setItem(data.classification)).catch(() => {})}
        />
      )}
    </div>
  )
}
