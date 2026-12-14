import React, { useEffect, useState } from 'react'
import { ClassificationBadge } from './ClassificationBadge.jsx'
import { ClassificationEditor } from './ClassificationEditor.jsx'
import { fetchClassification, fromTechnology, useDesignationTaxonomy } from './designationsApi.js'
import './designations.css'

/**
 * The Designation line of Add / Edit candidate, under Technology.
 *
 * A new candidate shows what the typed Technology will read as (provisional
 * until someone verifies it from the resume). A saved candidate shows its
 * classification, and an administrator can review it here. The candidate's
 * Technology value itself is never rewritten by this.
 */
export function CandidateDesignationField({ candidateId, technology, row }) {
  const [open, setOpen] = useState(false)
  // Asked for only when needed: a review opened, or a new candidate's typed value to read.
  const { taxonomy, canEdit } = useDesignationTaxonomy(open || (!candidateId && Boolean(String(technology || '').trim())))
  const [item, setItem] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!open || !candidateId) return undefined
    let live = true
    fetchClassification(candidateId)
      .then((data) => live && setItem(data.classification))
      .catch((e) => live && setError(String(e.message || e)))
    return () => { live = false }
  }, [open, candidateId])

  // What the typed value reads as, before it is saved.
  const typed = fromTechnology(taxonomy, technology)
  const typedDesignation = (taxonomy?.designations || []).find((d) => d.id === typed.designation_id)
  const changedSinceSave = candidateId && row && (row.technology || '') !== (technology || '')
  const shown = item || (row && !changedSinceSave ? row : null)

  return (
    <div className={`cand-field cand-designation-field${open ? ' cand-designation-field--open' : ''}`}>
      <span className="cand-field-label">Designation</span>
      {shown ? (
        <ClassificationBadge row={shown} showStack />
      ) : (
        <span className="desig-editor__hint">
          {typedDesignation
            ? `Will read as ${typedDesignation.label} (provisional until verified from the resume)`
            : technology
              ? 'Verification required: the technology does not name one designation'
              : 'Chosen technology decides the provisional designation'}
        </span>
      )}
      {candidateId && (
        <button
          type="button"
          className="cand-btn cand-btn--ghost cand-btn--xs"
          aria-expanded={open}
          onClick={() => setOpen((value) => !value)}
        >
          {open ? 'Close designation' : 'Designation'}
        </button>
      )}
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
