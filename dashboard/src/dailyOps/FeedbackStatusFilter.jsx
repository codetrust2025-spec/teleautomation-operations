import React, { useEffect, useId, useRef, useState } from 'react'
import { Icon } from '../components/ui/Icon.jsx'
import { AnchoredPopover } from '../components/ui/AnchoredPopover.jsx'
import { toFilterList } from './DailyOpsFilterMenu.jsx'
import { FEEDBACK_FILTER_VALUES, feedbackMeta } from './feedbackScale.js'
import { INTERVIEW_STATUSES } from './interviewStatuses.js'

/** The one status whose rows carry feedback, and so the one that offers it. */
export const FEEDBACK_STATUS = 'attended'

/**
 * Status filter (owner, 20 Dec 2026): the values the Status column shows --
 * Pending, Attended, Not attended, Technical issue, Cancelled, Rescheduled,
 * Awaiting new slot, Re-Service -- in the column's own pills, each with how
 * many interviews in the current view have it. One at a time: it is the same
 * choice as the counters above the table, so the two never disagree, and a
 * second click on the chosen one lets it go.
 *
 * Attended opens its feedback in a panel beside the statuses (owner, 21 Dec
 * 2026: not below Attended, which pushed the other statuses down and made
 * the menu scroll) -- Good, Excellent, Average, Needs Improvement, Negative,
 * several at once (owner's mockup, 15 Nov) -- and only Attended: no other
 * status records feedback. The menu widens to hold the panel and every status
 * stays where it was. Choosing anything else, here, on a counter or with
 * Reset, clears the feedback (DailyOpsPanel).
 *
 * Every click applies at once; there is no Apply button. The counts are over
 * the rows loaded for the period and the other filters, before this one, so
 * a choice does not turn the others' counts to 0.
 */
export function StatusFilter({
  status = '',
  statusCounts = {},
  onStatusChange,
  feedback = [],
  feedbackCounts = {},
  onFeedbackChange,
}) {
  const [open, setOpen] = useState(false)
  const wrapRef = useRef(null)
  const triggerRef = useRef(null)
  const menuId = useId()

  const feedbackOpen = status === FEEDBACK_STATUS
  const chosenFeedback = feedbackOpen ? toFilterList(feedback) : []
  const count = (status ? 1 : 0) + chosenFeedback.length

  useEffect(() => {
    if (!open) return undefined
    function onPointerDown(e) {
      if (wrapRef.current?.contains(e.target)) return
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
    if (!open) return
    const menu = wrapRef.current?.querySelector('.ops-feedback-filter-menu')
    const first = menu?.querySelector('input:checked') || menu?.querySelector('input')
    first?.focus({ preventScroll: true })
  }, [open])

  return (
    <div className="ops-levels-filter ops-feedback-filter" ref={wrapRef}>
      <button
        ref={triggerRef}
        type="button"
        className={`ops-levels-trigger${open ? ' ops-levels-trigger--open' : ''}${count ? ' ops-levels-trigger--active' : ''}`}
        onClick={() => setOpen(prev => !prev)}
        aria-haspopup="true"
        aria-expanded={open}
        aria-controls={menuId}
        aria-label={count ? `Status filter (${count} selected)` : 'Status filter'}
        title={describeStatusChoice(status, chosenFeedback) || 'Filter by interview status'}
      >
        <Icon name="bar-chart" size={14} strokeWidth={2.1} />
        <span className="ops-levels-trigger__label">Status</span>
        {count > 0 && <span className="ops-levels-trigger__badge" aria-hidden="true">({count})</span>}
        <span className="ops-levels-trigger__chevron" aria-hidden="true">
          <Icon name="chevron-down" size={13} strokeWidth={2.2} />
        </span>
      </button>

      {open && (
        <>
          {/* Phones only (CSS): the page is dimmed behind the menu. */}
          <div className="ops-levels-backdrop" aria-hidden="true" onClick={() => setOpen(false)} />
          <AnchoredPopover
            anchorRef={triggerRef}
            gap={8}
            className={`ops-levels-menu ops-feedback-filter-menu${feedbackOpen ? ' ops-feedback-filter-menu--with-feedback' : ''}`}
            id={menuId}
          >
            <div className="ops-levels-menu__head">
              <span className="ops-levels-menu__title">Status</span>
            </div>
            <StatusFilterOptions
              status={status}
              statusCounts={statusCounts}
              onStatusChange={onStatusChange}
              feedback={chosenFeedback}
              feedbackCounts={feedbackCounts}
              onFeedbackChange={onFeedbackChange}
            />
          </AnchoredPopover>
        </>
      )}
    </div>
  )
}

/** "Status: Attended · Good, Excellent", or '' with nothing chosen. */
export function describeStatusChoice(status, feedback = []) {
  const entry = INTERVIEW_STATUSES.find(s => s.filterValue === status)
  if (!entry) return ''
  const chosen = status === FEEDBACK_STATUS ? toFilterList(feedback) : []
  const tail = chosen.length ? ` · ${chosen.map(v => feedbackMeta(v)?.label || v).join(', ')}` : ''
  return `Status: ${entry.label}${tail}`
}

/**
 * The Status list: one row per status, and while Attended is chosen its
 * feedback in a panel of its own beside the list (after it on a narrow
 * phone, where two columns do not fit). The Status button shows it on wider
 * screens; on a phone it is a section of Profile + Round.
 */
export function StatusFilterOptions({
  status = '',
  statusCounts = {},
  onStatusChange,
  feedback = [],
  feedbackCounts = {},
  onFeedbackChange,
}) {
  const name = useId()
  const feedbackOpen = status === FEEDBACK_STATUS
  return (
    <div className={`ops-status-filter${feedbackOpen ? ' ops-status-filter--with-feedback' : ''}`}>
      <div className="ops-feedback-filter-list ops-status-filter-list" role="radiogroup" aria-label="Interview status">
        {INTERVIEW_STATUSES.map(entry => {
          const checked = status === entry.filterValue
          const count = statusCounts[entry.countKey] || 0
          return (
            <label
              key={entry.filterValue}
              className={`ops-feedback-filter-option ops-status-filter-option${checked ? ' ops-feedback-filter-option--checked' : ''}`}
            >
              <input
                type="radio"
                name={name}
                value={entry.filterValue}
                checked={checked}
                // A newly chosen status arrives here (click or arrow key); a
                // click on the one already chosen lets it go (onClick).
                onChange={() => onStatusChange?.(entry.filterValue)}
                onClick={() => { if (checked) onStatusChange?.('') }}
                aria-label={`${entry.label} (${count})`}
              />
              <span className="ops-levels-option__box ops-levels-option__box--radio" aria-hidden="true" />
              <span className={`ops-attendance-status ops-attendance-status--${entry.tone} ops-status-filter-pill`}>{entry.label}</span>
              <span className="ops-feedback-filter-count" aria-hidden="true">({count})</span>
            </label>
          )
        })}
      </div>
      {feedbackOpen && (
        <div className="ops-status-filter-feedback">
          <span className="ops-status-filter-feedback__label" aria-hidden="true">Feedback</span>
          <FeedbackStatusOptions selected={feedback} counts={feedbackCounts} onChange={onFeedbackChange} />
        </div>
      )}
    </div>
  )
}

/** The feedback options: the five, then any off-scale value rows carry or that is ticked. */
export function feedbackFilterOptions(selected, counts) {
  const chosen = toFilterList(selected)
  const extras = Object.keys(counts || {})
    .filter(value => !FEEDBACK_FILTER_VALUES.includes(value) && counts[value] > 0)
    .sort()
  // A ticked value stays listed even if the period no longer has it.
  const stale = chosen.filter(value => !FEEDBACK_FILTER_VALUES.includes(value) && !extras.includes(value))
  return [...FEEDBACK_FILTER_VALUES, ...extras, ...stale].map(value => feedbackMeta(value))
}

/**
 * Attended's feedback checkboxes with their badges and counts, several at
 * once (any of them). A stored value off the scale (the legacy "positive") is
 * listed after the five while any attended row in view carries it, so no row
 * is unreachable.
 */
export function FeedbackStatusOptions({ selected = [], counts = {}, onChange }) {
  const chosen = toFilterList(selected)
  const chosenSet = new Set(chosen)
  const options = feedbackFilterOptions(chosen, counts)

  function toggle(value) {
    // Kept in the menu's order, whatever order they were ticked in.
    const order = options.map(o => o.value)
    onChange?.(chosenSet.has(value)
      ? chosen.filter(v => v !== value)
      : order.filter(v => v === value || chosenSet.has(v)))
  }

  return (
    <div className="ops-feedback-filter-list" role="group" aria-label="Attended feedback">
      {options.map(option => {
        const checked = chosenSet.has(option.value)
        const count = counts[option.value] || 0
        return (
          <label
            key={option.value}
            className={`ops-feedback-filter-option${checked ? ' ops-feedback-filter-option--checked' : ''}`}
          >
            <input
              type="checkbox"
              checked={checked}
              onChange={() => toggle(option.value)}
              aria-label={`${option.label} (${count})`}
            />
            <span className="ops-levels-option__box" aria-hidden="true">
              {checked && <Icon name="check" size={11} strokeWidth={3} />}
            </span>
            <span className={`ops-feedback-pill ops-feedback-pill--${option.tone} ops-feedback-filter-pill`} data-feedback={option.value}>
              {option.label}
            </span>
            <span className="ops-feedback-filter-count" aria-hidden="true">({count})</span>
          </label>
        )
      })}
    </div>
  )
}
