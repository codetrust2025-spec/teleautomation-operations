import React from 'react'
import { statusLabel } from './designationsApi.js'
import './designations.css'

/**
 * A candidate's designation with its verification status. A provisional or
 * unverified designation says so; nothing reads as confirmed unless a person
 * confirmed it from the resume.
 */
export function ClassificationBadge({ row, compact = false, showStack = false }) {
  if (!row) return null
  const status = row.classification_status || 'verification_required'
  const unclassified = !row.designation_id || row.designation_id === 'unclassified'
  // The status pill already says "Verification required"; the label need not repeat it.
  const label = unclassified ? 'Unclassified' : row.designation
  const title = [
    row.designation || 'Unclassified (verification required)',
    row.technology_stack && `Stack: ${row.technology_stack}`,
    `Status: ${statusLabel(status)}`,
    row.technology && `As entered: ${row.technology}`,
  ].filter(Boolean).join('\n')
  return (
    <span className={`desig-badge desig-badge--${status}${compact ? ' desig-badge--compact' : ''}`} title={title}>
      <span className="desig-badge__main">
        <span className="desig-badge__dot" aria-hidden="true" />
        <span className="desig-badge__label">{label}</span>
      </span>
      {showStack && row.technology_stack && row.technology_stack !== 'Not recorded' && (
        <span className="desig-badge__stack">{row.technology_stack}</span>
      )}
      <span className="desig-badge__status">{statusLabel(status)}</span>
    </span>
  )
}
