import React from 'react'
import { designationFilterOptions, useDesignationTaxonomy } from './designationsApi.js'

/**
 * The designation field for the Candidates Filters popup (verification status
 * is the administrators' review, not a filter here). Mounted only while the
 * popup is open, so the taxonomy is asked for then; its designations come from features/designation_taxonomy.json, so a
 * new one needs no change here.
 */
export function DesignationFilterFields({ field }) {
  const { taxonomy } = useDesignationTaxonomy()
  const options = [
    { value: 'all', label: 'All designations' },
    ...designationFilterOptions(taxonomy).map((d) => ({ value: d.value, label: d.label })),
  ]
  return (
    <>
      {field('designation', 'Technical Designation', 'Filter by Technical Designation', options)}
    </>
  )
}
