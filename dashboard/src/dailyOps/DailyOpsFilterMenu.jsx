import React, { useEffect, useId, useMemo, useRef, useState } from 'react'
import { Icon } from '../components/ui/Icon.jsx'
import { FilterButton, FilterField, FilterPanel, SortSelect } from '../components/ui/Filters.jsx'
import { DEFAULT_ROSTER_SORT, ROSTER_SORT_OPTIONS, rosterSortLabel } from './rosterSort.js'

/**
 * Filters for Daily Ops / Interview roster (multi-select since Nov 2026).
 *
 * - Trigger: [icon] Filters (n) [summary] [chevron]; n counts every chosen value.
 * - Panel: a floating panel under the button (AnchoredPopover) with one checkbox list
 *   per field (Candidate, searchable, and Attendee) and Sort by. Profiles and
 *   rounds are filtered by the Profile + Round control beside it (15 Nov).
 * - Matching: values inside one field are alternatives (one attendee OR another);
 *   different fields must all match (that level AND that attendee).
 * - Nothing changes until Apply. There is no clear or reset in here: the one
 *   Reset beside Refresh puts every filter back (owner, 25 Nov).
 */

/** A filter value as a clean list: older callers pass one string. */
export function toFilterList(value) {
  if (Array.isArray(value)) return value.filter(v => typeof v === 'string' && v.trim() !== '')
  if (typeof value === 'string' && value.trim() !== '') return [value]
  return []
}

/** "HR, L2 +1" -- a short, readable form of a field's choices. */
export function summariseValues(values, max = 2) {
  const list = toFilterList(values)
  if (list.length <= max) return list.join(', ')
  return `${list.slice(0, max).join(', ')} +${list.length - max}`
}

// Profile and round are filtered by the Profile + Round control, not here.
const FIELD_KEYS = ['candidate', 'attendee', 'designation']

function countValues(state) {
  return FIELD_KEYS.reduce((sum, key) => sum + state[key].length, 0)
    + (state.sort !== DEFAULT_ROSTER_SORT ? 1 : 0)
}

function MultiSelectField({
  id,
  label,
  groupLabel,
  options,
  selected,
  onChange,
  searchable = false,
  searchPlaceholder = 'Search...',
  layout = 'chips',
  anyLabel,
}) {
  const [query, setQuery] = useState('')
  const selectedSet = useMemo(() => new Set(selected), [selected])
  // In a long scrolling list, what was already chosen when the panel opened
  // comes first, so a ticked name is never hidden below the fold. Taken once
  // per opening: moving a row as it is ticked would jump under the pointer.
  const [pinned] = useState(() => (layout === 'list' ? selected : []))
  // A chosen value stays on the list even when the period no longer has it,
  // so it can still be seen and unticked.
  const allOptions = useMemo(() => {
    const known = new Set(options.map(o => o.value))
    const extra = selected.filter(v => !known.has(v)).map(v => ({ value: v, label: v }))
    const list = [...extra, ...options]
    if (!pinned.length) return list
    const first = new Set(pinned)
    return [...list.filter(o => first.has(o.value)), ...list.filter(o => !first.has(o.value))]
  }, [options, selected, pinned])
  const needle = query.trim().toLowerCase()
  const shown = needle
    ? allOptions.filter(o => o.label.toLowerCase().includes(needle))
    : allOptions

  function toggle(value) {
    onChange(selectedSet.has(value) ? selected.filter(v => v !== value) : [...selected, value])
  }

  return (
    <div className="ops-filter-field" role="group" aria-labelledby={`${id}-label`}>
      <div className="ops-filter-field__head">
        <span id={`${id}-label`} className="ops-filter-field__label">{label}</span>
        <span className="ops-filter-field__state" aria-live="polite">
          {selected.length ? `${selected.length} selected` : anyLabel}
        </span>
      </div>
      {searchable && (
        <label className="ops-filter-field__search">
          <span className="ops-filter-field__search-icon" aria-hidden="true">
            <Icon name="search" size={13} />
          </span>
          <input
            type="search"
            value={query}
            onChange={e => setQuery(e.target.value)}
            placeholder={searchPlaceholder}
            aria-label={`Search ${label.toLowerCase()} options`}
          />
        </label>
      )}
      <div
        className={`ops-filter-options ops-filter-options--${layout}`}
        role="group"
        aria-label={groupLabel}
      >
        {shown.length === 0 && (
          <p className="ops-filter-options__empty">
            {allOptions.length ? 'No match' : 'None in this period'}
          </p>
        )}
        {shown.map(option => {
          const checked = selectedSet.has(option.value)
          return (
            <label
              key={option.value}
              className={`ops-filter-option${checked ? ' ops-filter-option--checked' : ''}`}
            >
              <input
                type="checkbox"
                checked={checked}
                onChange={() => toggle(option.value)}
                aria-label={option.label}
              />
              <span className="ops-filter-option__box" aria-hidden="true">
                {checked && <Icon name="check" size={11} strokeWidth={3} />}
              </span>
              <span className="ops-filter-option__label">{option.label}</span>
              {option.hint != null && option.hint !== '' && (
                <span className="ops-filter-option__hint" aria-hidden="true">{option.hint}</span>
              )}
            </label>
          )
        })}
      </div>
    </div>
  )
}

export function DailyOpsFilterMenu({
  // Applied values: a list per field (a single string is still accepted)
  candidateFilter = [],
  attendeeFilter = [],
  sortOrder = DEFAULT_ROSTER_SORT,
  // Options
  candidateOptions = [],
  attendeeOptions = ['Tool'],
  // Designation (taxonomy ids), offered only where options are passed:
  // [{ id, label, count }] from the range summary's designation_options.
  designationFilter = [],
  designationOptions = null,
  // Called with { candidate, attendee, designation } as lists, and sort
  onApply,
}) {
  const [open, setOpen] = useState(false)
  const triggerRef = useRef(null)
  const panelRef = useRef(null)
  const panelId = useId()

  // Keyed on the values, not the arrays: a caller's inline or default `[]` is
  // a new array every render, and the draft-sync effect below would loop.
  const appliedKey = JSON.stringify([
    toFilterList(candidateFilter),
    toFilterList(attendeeFilter),
    sortOrder || DEFAULT_ROSTER_SORT,
    toFilterList(designationFilter),
  ])
  const applied = useMemo(() => {
    const [candidate, attendee, sort, designation] = JSON.parse(appliedKey)
    return { candidate, attendee, sort, designation }
  }, [appliedKey])
  const designationList = (designationOptions || []).map(item => ({
    value: item.id,
    label: item.label,
    hint: item.count ? String(item.count) : '',
  }))
  const designationLabel = id => designationList.find(item => item.value === id)?.label || id

  const [draft, setDraft] = useState(applied)
  const setDraftField = key => value => setDraft(prev => ({ ...prev, [key]: value }))

  // The panel opens on what is applied; unapplied ticks are dropped on close.
  useEffect(() => {
    if (open) setDraft(applied)
  }, [open, applied])

  const appliedCount = countValues(applied)
  const draftCount = countValues(draft)

  const summaryParts = [
    applied.candidate.length && summariseValues(applied.candidate, 1),
    applied.attendee.length && summariseValues(applied.attendee),
    applied.designation.length && summariseValues(applied.designation.map(designationLabel), 1),
  ].filter(Boolean)
  const summary = summaryParts.join(' · ')
  const fullSummary = [
    applied.candidate.length && `Candidate: ${applied.candidate.join(', ')}`,
    applied.attendee.length && `Attendee: ${applied.attendee.join(', ')}`,
    applied.designation.length && `Designation: ${applied.designation.map(designationLabel).join(', ')}`,
    applied.sort !== DEFAULT_ROSTER_SORT && `Sort: ${rosterSortLabel(applied.sort)}`,
  ].filter(Boolean).join('\n')

  // Close on outside click or Escape
  useEffect(() => {
    if (!open) return undefined

    function onPointerDown(e) {
      if (triggerRef.current?.contains(e.target)) return
      if (panelRef.current?.contains(e.target)) return
      setOpen(false)
    }

    function onKeyDown(e) {
      if (e.key === 'Escape') {
        e.stopPropagation()
        setOpen(false)
        triggerRef.current?.focus()
      }
    }

    document.addEventListener('mousedown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('mousedown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [open])

  useEffect(() => {
    if (open) panelRef.current?.querySelector('input, select, button')?.focus({ preventScroll: true })
  }, [open])

  function emit(state) {
    onApply?.({
      candidate: state.candidate,
      attendee: state.attendee,
      sort: state.sort,
      ...(designationOptions ? { designation: state.designation } : {}),
    })
    setOpen(false)
    triggerRef.current?.focus()
  }

  function handleApply(e) {
    e?.preventDefault()
    emit(draft)
  }

  const candidateList = candidateOptions.map(item => ({
    value: item.name,
    label: item.name,
    hint: item.scheduled ? String(item.scheduled) : '',
  }))
  const simple = list => list.map(v => ({ value: v, label: v }))

  return (
    <div className="ops-filter-dropdown-wrap">
      <FilterButton
        ref={triggerRef}
        count={appliedCount}
        open={open}
        summary={summary}
        onClick={() => setOpen(prev => !prev)}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={panelId}
        title={fullSummary || 'Filter interviews'}
      />

      {open && (
        <>
          <div className="ops-filter-backdrop" aria-hidden="true" onClick={() => setOpen(false)} />
          {/* Under the button, right edges together, kept inside the
              viewport and above the fold by the shared panel: Filters moves
              with the width (it wraps under the search between 768 and
              1100px), so no one alignment fits. No Reset in here: the one
              Reset sits beside Refresh (owner, 25 Nov). */}
          <FilterPanel
            ref={panelRef}
            anchorRef={triggerRef}
            id={panelId}
            label="Filter interviews"
            onApply={handleApply}
            applyCount={draftCount}
          >
            <MultiSelectField
              id={`${panelId}-candidate`}
              label="Candidate"
              groupLabel="Candidate filter"
              anyLabel="All candidates"
              options={candidateList}
              selected={draft.candidate}
              onChange={setDraftField('candidate')}
              searchable
              searchPlaceholder="Search candidates..."
              layout="list"
            />
            <MultiSelectField
              id={`${panelId}-attendee`}
              label="Attendee"
              groupLabel="Attendee filter"
              anyLabel="Everyone"
              options={simple(attendeeOptions)}
              selected={draft.attendee}
              onChange={setDraftField('attendee')}
            />
            {designationOptions && (
              <MultiSelectField
                id={`${panelId}-designation`}
                label="Designation"
                groupLabel="Designation filter"
                anyLabel="All designations"
                options={designationList}
                selected={draft.designation}
                onChange={setDraftField('designation')}
                layout="list"
              />
            )}
            <FilterField label="Sort by">
              <SortSelect
                label="Sort by"
                id={`${panelId}-sort`}
                value={draft.sort}
                options={ROSTER_SORT_OPTIONS}
                onChange={setDraftField('sort')}
              />
            </FilterField>
          </FilterPanel>
        </>
      )}
    </div>
  )
}
