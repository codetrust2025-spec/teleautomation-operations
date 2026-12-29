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
  const target = row.designation_basis === 'target'
  const title = [
    row.designation || 'Unclassified (verification required)',
    target && 'Target role: what the candidate is aiming for, not what the resume shows',
    row.technology_stack && `Stack: ${row.technology_stack}`,
    `Status: ${statusLabel(status)}`,
    row.technology && `As entered: ${row.technology}`,
  ].filter(Boolean).join('\n')
  return (
    <span className={`desig-badge desig-badge--${status}${target ? ' desig-badge--target' : ''}${compact ? ' desig-badge--compact' : ''}`} title={title}>
      <span className="desig-badge__main">
        <span className="desig-badge__dot" aria-hidden="true" />
        <span className="desig-badge__label">{label}</span>
      </span>
      {showStack && row.technology_stack && row.technology_stack !== 'Not recorded' && (
        <span className="desig-badge__stack">{row.technology_stack}</span>
      )}
      {target && <span className="desig-badge__target">Target role</span>}
      <span className="desig-badge__status">{statusLabel(status)}</span>
    </span>
  )
}
