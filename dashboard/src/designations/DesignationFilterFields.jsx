import React from 'react'
import { STATUS_LABELS, useDesignationTaxonomy } from './designationsApi.js'

const STATUS_OPTIONS = [
  { value: 'all', label: 'Any status' },
  ...Object.entries(STATUS_LABELS).map(([value, label]) => ({ value, label })),
]

/**
 * Designation and verification-status fields for the Candidates Filters
 * popup. Mounted only while the popup is open, so the taxonomy is asked for
 * then; its designations come from features/designation_taxonomy.json, so a
 * new one needs no change here.
 */
export function DesignationFilterFields({ field }) {
  const { taxonomy } = useDesignationTaxonomy()
  const options = [
    { value: 'all', label: 'All designations' },
    ...(taxonomy?.designations || []).map((d) => ({ value: d.id, label: d.label })),
  ]
  return (
    <>
      {field('designation', 'Designation', 'Filter by designation', options)}
      {field('classification', 'Verification', 'Filter by verification status', STATUS_OPTIONS)}
    </>
  )
}
