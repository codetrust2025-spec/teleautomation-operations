import React from 'react'
import { DesignationSelect } from './DesignationPickers.jsx'
import { cleanDesignation } from './designationsApi.js'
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
 * Technical Designation in Add / Edit candidate: one searchable dropdown of
 * the designation master, and nothing else.
 *
 * The stack, skills and verification a record holds stay on it, unseen here:
 * the draft carries them through a save. Choosing the designation the record
 * opened on restores its stack and skills exactly, so saving changes nothing;
 * another designation takes that designation's default stack (never a stack
 * of a different role) and keeps the skills. What is chosen is saved as
 * provisional; verifying is the administrators' audit (Candidates > More >
 * Designations), and a verified record is read-only to everyone else.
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
  const draft = value || classificationDraft(null)
  const opened = classificationDraft(candidateId ? row : null)
  const locked = Boolean(candidateId && row?.classification_status === 'verified' && !canEdit)

  const setDesignation = (id) => {
    if (opened.designation_id && id === opened.designation_id) {
      onChange({ ...opened })
      return
    }
    const found = (taxonomy?.designations || []).find((d) => d.id === id)
    onChange({ ...draft, designation_id: id, stack_id: found?.default_stack || '' })
  }

  return (
    <div className="cand-designation-block">
      <div className="cand-field">
        <span className="cand-field-label">Technical Designation</span>
        <DesignationSelect
          taxonomy={taxonomy}
          value={draft.designation_id}
          onChange={setDesignation}
          onOpen={onWantTaxonomy}
          heldLabel={draft.designation_id && draft.designation_id === row?.designation_id ? cleanDesignation(row?.designation) : ''}
          disabled={locked}
          invalid={invalid}
        />
        {warning}
      </div>
      {locked && (
        <div className="cand-designation-block__meta">
          <span>Only an administrator can change this designation.</span>
        </div>
      )}
    </div>
  )
}
