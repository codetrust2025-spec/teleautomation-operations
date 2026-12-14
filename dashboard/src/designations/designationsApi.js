import { useEffect, useState } from 'react'
import { API } from '../config.js'

/**
 * Designations, technology stacks and each candidate's classification.
 *
 * The taxonomy is the server's (features/designation_taxonomy.json): every
 * dropdown, filter and label here is built from it, so a new designation is
 * one edit to that file and no change in this folder.
 */

export const STATUS_LABELS = {
  verified: 'Verified',
  provisional: 'Provisional',
  verification_required: 'Verification required',
}

export const STATUS_ORDER = ['verification_required', 'provisional', 'verified']

async function getJson(path) {
  const res = await fetch(`${API}${path}`, { credentials: 'include', cache: 'no-store' })
  const data = await res.json().catch(() => ({}))
  if (!res.ok || data.status !== 'ok') {
    throw new Error(data.message || data.detail || `Request failed (${res.status})`)
  }
  return data
}

async function sendJson(path, method, body) {
  const res = await fetch(`${API}${path}`, {
    method,
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  })
  const data = await res.json().catch(() => ({}))
  if (res.status === 403) throw new Error('Only an administrator can change a classification')
  if (!res.ok || data.status !== 'ok') {
    throw new Error(data.message || data.detail || `Request failed (${res.status})`)
  }
  return data
}

let taxonomyPromise = null

/** The taxonomy, fetched once per page load. */
export function fetchTaxonomy({ force = false } = {}) {
  if (!taxonomyPromise || force) {
    taxonomyPromise = getJson('/designations/taxonomy').catch((error) => {
      taxonomyPromise = null
      throw error
    })
  }
  return taxonomyPromise
}

/** For tests: forget the cached taxonomy. */
export function resetTaxonomyCache() {
  taxonomyPromise = null
}

/** The taxonomy, read only once `enabled` (a closed popup asks nothing). */
export function useDesignationTaxonomy(enabled = true) {
  const [state, setState] = useState({ taxonomy: null, canEdit: false, error: '' })
  useEffect(() => {
    if (!enabled) return undefined
    let live = true
    fetchTaxonomy()
      .then((data) => live && setState({ taxonomy: data.taxonomy, canEdit: Boolean(data.can_edit), error: '' }))
      .catch((error) => live && setState({ taxonomy: null, canEdit: false, error: String(error.message || error) }))
    return () => { live = false }
  }, [enabled])
  return state
}

export function fetchDesignationSummary(params = {}) {
  const qs = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value && value !== 'all') qs.set(key, value)
  }
  return getJson(`/designations/summary${qs.toString() ? `?${qs}` : ''}`)
}

export function fetchReviewQueue({ status = 'all', designation = 'all', search = '' } = {}) {
  const qs = new URLSearchParams()
  if (status && status !== 'all') qs.set('status', status)
  if (designation && designation !== 'all') qs.set('designation', designation)
  if (search.trim()) qs.set('search', search.trim())
  return getJson(`/designations/review${qs.toString() ? `?${qs}` : ''}`)
}

export function fetchClassification(candidateId) {
  return getJson(`/candidates/${encodeURIComponent(candidateId)}/classification`)
}

export function saveClassification(candidateId, body) {
  return sendJson(`/candidates/${encodeURIComponent(candidateId)}/classification`, 'PUT', body)
}

export function verifyClassification(candidateId, body) {
  return sendJson(`/candidates/${encodeURIComponent(candidateId)}/classification/verify`, 'POST', body)
}

export function suggestDesignation(skills) {
  return sendJson('/designations/suggest', 'POST', { skills })
}

export const designationExportUrl = () => `${API}/designations/export.csv`

export const resumePreviewUrl = (candidateId, resumeId) =>
  `${API}/candidates/${encodeURIComponent(candidateId)}/resumes/${encodeURIComponent(resumeId)}/preview`

/** Dropdown options for designations, grouped by family, from the taxonomy. */
export function designationGroups(taxonomy) {
  const groups = new Map()
  for (const item of taxonomy?.designations || []) {
    const family = item.family || 'Other'
    if (!groups.has(family)) groups.set(family, [])
    groups.get(family).push(item)
  }
  return [...groups.entries()].map(([family, items]) => ({ family, items }))
}

export function stackOptions(taxonomy) {
  return (taxonomy?.stacks || []).map((item) => ({ value: item.id, label: item.label }))
}

/**
 * Designation filter options from rows that carry `designation_id` and
 * `designation` (candidate or interview rows): what is actually present, with
 * counts, most common first.
 */
export function designationOptionsFromRows(rows) {
  const counts = new Map()
  for (const row of rows || []) {
    const id = row?.designation_id || 'unclassified'
    const entry = counts.get(id) || { value: id, label: row?.designation || id, count: 0 }
    entry.count += 1
    counts.set(id, entry)
  }
  return [...counts.values()].sort((a, b) => b.count - a.count || a.label.localeCompare(b.label))
}

export function rowMatchesDesignation(row, designation) {
  if (!designation || designation === 'all') return true
  return (row?.designation_id || 'unclassified') === designation
}

export function statusLabel(status) {
  return STATUS_LABELS[status] || 'Verification required'
}

/** The taxonomy's comparison key (features/designation_taxonomy.alias_key). */
export function aliasKey(text) {
  return String(text ?? '').trim().toLowerCase().replace(/[_.-]/g, ' ').split(/\s+/).filter(Boolean).join(' ')
}

/**
 * What a typed Technology value alone suggests, read exactly as the server
 * reads it (designation_taxonomy.from_technology): a designation only where
 * the value plainly names one, otherwise at most a stack.
 */
export function fromTechnology(taxonomy, technology) {
  const key = aliasKey(technology)
  if (!key || !taxonomy) return { designation_id: null, stack_id: null }
  const designation = (taxonomy.designations || []).find(
    (d) => (d.technology_aliases || []).some((alias) => aliasKey(alias) === key),
  )
  const stack = (taxonomy.stacks || []).find(
    (s) => (s.technology_aliases || []).some((alias) => aliasKey(alias) === key),
  )
  return {
    designation_id: designation?.id || null,
    stack_id: stack?.id || designation?.default_stack || null,
  }
}

/** What an audit import would change. Writes nothing. */
export function previewImport(seed) {
  return sendJson('/designations/import/preview', 'POST', { seed })
}

/** Apply a previewed import; the server refuses without the confirmation. */
export function applyImport(seed) {
  return sendJson('/designations/import/apply', 'POST', { seed, confirm: 'APPLY' })
}

/**
 * The stacks offered once a designation is chosen, in the order the master
 * lists them: its default first, then the others it names, and "not recorded"
 * last (features/designation_taxonomy.stacks_for).
 */
export function stacksFor(taxonomy, designationId) {
  const designation = (taxonomy?.designations || []).find((d) => d.id === designationId)
  if (!designation) return []
  const ids = [designation.default_stack, ...(designation.stacks || [])]
  if (!ids.includes('not_recorded')) ids.push('not_recorded')
  const known = new Map((taxonomy?.stacks || []).map((s) => [s.id, s]))
  return [...new Set(ids)].filter((id) => known.has(id)).map((id) => ({ value: id, label: known.get(id).label }))
}

/**
 * The designation options every form and filter offers: the precise roles,
 * grouped by family. A designation the master keeps only for records the audit
 * could not place (specific=false) is offered only to show the value already
 * held (`keep`); "unclassified" only where `withUnclassified` is asked.
 */
export function designationOptions(taxonomy, { keep = '', withUnclassified = false } = {}) {
  return (taxonomy?.designations || [])
    .filter((d) => (d.id === 'unclassified' ? withUnclassified || keep === d.id : d.specific || d.id === keep))
    .map((d) => ({ value: d.id, label: d.label, group: d.family || 'Other' }))
}

/** The skills the master names, for the secondary-skills picker. */
export function skillOptions(taxonomy) {
  return (taxonomy?.skills || []).map((s) => ({ value: s.label, label: s.label }))
}

/** A designation's name, or '' when it is not in the master. */
export function designationLabel(taxonomy, designationId) {
  return (taxonomy?.designations || []).find((d) => d.id === designationId)?.label || ''
}

/**
 * The plain designation name regular screens show: the master's label without
 * its qualifier -- "DevOps Engineer (cloud unverified)" reads "DevOps
 * Engineer", "Unclassified (verification required)" reads "Unclassified".
 * Verification status, target-role basis and the technology as entered stay
 * on the record for the administrators' review; they are not shown here.
 */
export function cleanDesignation(label) {
  return String(label || '').replace(/\s*\([^()]*\)\s*$/, '').trim()
}

/** A row's designation as regular screens show it: one clean name. */
export function designationName(row) {
  if (!row?.designation_id || row.designation_id === 'unclassified') return 'Unclassified'
  return cleanDesignation(row.designation) || 'Unclassified'
}

/**
 * The options every designation FILTER offers (Candidates, Daily Ops,
 * Bookings Analytics, Active candidates): every designation in the master, in
 * its order, so each filter lists the same names and can find every record --
 * a record the audit could not place included. `counts` ({ id: n }) adds how
 * many rows hold each; without the master (not loaded yet) the rows' own.
 */
export function designationFilterOptions(taxonomy, counts = null) {
  const list = (taxonomy?.designations || []).map((d) => ({ value: d.id, label: cleanDesignation(d.label), count: counts ? counts[d.id] || 0 : undefined }))
  if (counts) {
    for (const [id, count] of Object.entries(counts)) {
      if (!list.some((o) => o.value === id)) list.push({ value: id, label: id, count })
    }
  }
  return list
}
