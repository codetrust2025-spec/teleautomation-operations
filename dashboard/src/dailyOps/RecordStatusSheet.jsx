/**
 * Record status (Phase 2, F5): the short sheet the Attended and Not attended
 * buttons open. Moved out of InterviewRoster.jsx (Phase 3) unchanged.
 */
import React, { useEffect, useRef, useState } from 'react'
import { API } from '../config.js'
import { formatClockTime } from '../utils/istTime.js'
import { Icon } from '../components/ui/Icon.jsx'
import { rowCompanyName as companyOf } from './companyName.js'
import { FEEDBACK_OPTIONS } from './feedbackScale.js'
import { GMAIL_MONITORING_REQUIRED_MESSAGE, fetchMonitoredGmail, requiresMonitoredGmail } from './attendedGmailGate.js'
import {
  RESUME_MISSING_MESSAGE, ROUND_MISSING_HANDLER_MESSAGE, ROUND_MISSING_MESSAGE,
  bookingHasNoRound, formatDayLabel, knownRound,
} from './rosterRules.js'
import { useInterviewAttendees } from './interviewAttendees.js'

/**
 * Record status (Phase 2, F5): Attended or Not attended straight from an
 * interview waiting for its status, instead of the whole Edit dialog. It asks
 * for exactly what that dialog asks for when the outcome changes -- who
 * attended, how it went (Attended), a note -- and stops on the same checks:
 * a missing round, a missing resume, and the monitored Gmail an L2, HR or
 * Final Profile-wise Attended needs. It saves through the same request.
 * Anything else (another outcome, the slot's fields, the round, a resume
 * upload) is one click away in the full Edit dialog.
 */
export function RecordStatusSheet({ row, initialStatus = 'attended', busy, canCorrectRound = false, onClose, onSave, onOpenFullEdit }) {
  const { attendees: ATTENDEES, defaultAttendee } = useInterviewAttendees()
  const [status, setStatus] = useState(initialStatus)
  const [attendee, setAttendee] = useState(row.interview_attendee_resolved || row.interview_attendee || defaultAttendee)
  const [feedback, setFeedback] = useState('')
  const [note, setNote] = useState('')
  const [error, setError] = useState('')
  const round = knownRound(row)
  const roundMissing = !round && !bookingHasNoRound(row)
  const resumeMissing = !!row.resume_missing
  const needsFeedback = status === 'attended'
  const gmailGated = requiresMonitoredGmail(row, { status, round })
  const [gmailCheck, setGmailCheck] = useState(null)
  const gmailAsked = useRef(false)
  const mounted = useRef(true)
  const firstControl = useRef(null)
  useEffect(() => { mounted.current = true; return () => { mounted.current = false } }, [])
  useEffect(() => {
    if (!gmailGated || gmailAsked.current) return
    gmailAsked.current = true
    setGmailCheck({ loading: true })
    fetchMonitoredGmail(API, row.id)
      .then(result => { if (mounted.current) setGmailCheck(result) })
      .catch(err => { if (mounted.current) setGmailCheck({ active: false, error: err.message }) })
  }, [gmailGated, row.id])
  useEffect(() => {
    firstControl.current?.focus()
    const closeOnEscape = event => { if (event.key === 'Escape') onClose() }
    document.addEventListener('keydown', closeOnEscape)
    return () => document.removeEventListener('keydown', closeOnEscape)
  }, [onClose])
  const gmailBlocked = gmailGated && gmailCheck?.active !== true
  const gmailMessage = gmailCheck?.error || GMAIL_MONITORING_REQUIRED_MESSAGE
  const roundMessage = canCorrectRound ? ROUND_MISSING_MESSAGE : ROUND_MISSING_HANDLER_MESSAGE
  const blocked = roundMissing || resumeMissing || gmailBlocked
  const canSubmit = !blocked && !!attendee && (!needsFeedback || !!feedback) && !!note.trim()
  const when = [formatDayLabel(row.date), [row.time, row.time_end].filter(Boolean).map(formatClockTime).join(' – ')].filter(Boolean).join(', ')
  const summary = [row.name, companyOf(row), when, round].filter(Boolean).join(' · ')
  async function submit(event) {
    event.preventDefault()
    setError('')
    if (roundMissing) { setError(roundMessage); return }
    if (resumeMissing) { setError(RESUME_MISSING_MESSAGE); return }
    if (gmailBlocked) { setError(gmailMessage); return }
    if (!attendee) { setError('Select who attended the interview.'); return }
    if (needsFeedback && !feedback) { setError('Select how the interview went (Interview feedback).'); return }
    if (!note.trim()) { setError('Please add a note about the interview.'); return }
    try {
      await onSave({
        slotChanged: false,
        noteChanged: false,
        noteRemark: note,
        statusChange: { status, attendee, feedback: needsFeedback ? feedback : '' },
      })
      onClose()
    } catch (err) {
      setError(err.message || 'Save failed')
    }
  }
  const chip = (selected, extra = '') => `ops-record-chip${selected ? ' is-selected' : ''}${extra}`
  return (
    <div className="cand-modal-backdrop ops-record-backdrop" onMouseDown={event => event.target === event.currentTarget && onClose()}>
      <form className="cand-modal ops-record-sheet" onSubmit={submit} role="dialog" aria-modal="true" aria-labelledby="ops-record-title">
        <header className="cand-modal-header">
          <div>
            <h3 className="cand-modal-title" id="ops-record-title">Record status</h3>
            <p className="cand-modal-sub">{summary}</p>
          </div>
          <button type="button" className="cand-modal-close" onClick={onClose} aria-label="Close">×</button>
        </header>
        <div className="ops-record-body">
          <fieldset className="ops-record-group">
            <legend>Status</legend>
            <div className="ops-record-status" role="radiogroup" aria-label="Status">
              {[['attended', 'Attended', 'check'], ['not_attended', 'Not attended', 'x']].map(([value, label, icon], index) => (
                <button
                  key={value}
                  ref={index === 0 ? firstControl : undefined}
                  type="button"
                  role="radio"
                  aria-checked={status === value}
                  className={chip(status === value, ` ops-record-status__btn ops-record-status__btn--${value}`)}
                  onClick={() => { setStatus(value); setError('') }}
                ><Icon name={icon} size={15} strokeWidth={2.4} />{label}</button>
              ))}
            </div>
          </fieldset>
          {roundMissing && <p className="ops-record-blocked" role="alert">{roundMessage}</p>}
          {!roundMissing && resumeMissing && <p className="ops-record-blocked" role="alert">{RESUME_MISSING_MESSAGE}</p>}
          {!roundMissing && !resumeMissing && gmailGated && (gmailCheck?.loading
            ? <p className="ops-record-hint" role="status">Checking the candidate's Gmail monitoring…</p>
            : gmailBlocked && <p className="ops-record-blocked" role="alert">{gmailMessage}</p>)}
          {(roundMissing || resumeMissing) && (
            <button type="button" className="cand-btn cand-btn--ghost ops-record-full" onClick={() => onOpenFullEdit(row)}>
              {roundMissing ? (canCorrectRound ? 'Open full edit to set the round' : 'Open full edit') : 'Open full edit to upload the resume'}
            </button>
          )}
          <fieldset className="ops-record-group">
            <legend>Attendee</legend>
            <div className="ops-record-chips" role="radiogroup" aria-label="Attendee (who attended the interview?)">
              {ATTENDEES.map(name => (
                <button key={name} type="button" role="radio" aria-checked={attendee === name} className={chip(attendee === name)} onClick={() => setAttendee(name)}>{name}</button>
              ))}
            </div>
          </fieldset>
          {needsFeedback && (
            <fieldset className="ops-record-group">
              <legend>Interview feedback <span className="cand-field-required-tag">Required</span></legend>
              <div className="ops-record-chips" role="radiogroup" aria-label="Interview feedback">
                {FEEDBACK_OPTIONS.map(option => (
                  <button key={option.value} type="button" role="radio" aria-checked={feedback === option.value} className={chip(feedback === option.value)} onClick={() => setFeedback(option.value)}>{option.label}</button>
                ))}
              </div>
            </fieldset>
          )}
          <label className="ops-record-group ops-record-note">
            <span className="ops-record-label">Note <span className="cand-field-required-tag">Required</span></span>
            <textarea className="cand-input" rows={2} value={note} onChange={event => setNote(event.target.value)} aria-label="Note" placeholder="Add a short note" />
          </label>
          {error && <p className="admin-error" role="alert">{error}</p>}
        </div>
        <footer className="cand-modal-footer">
          <button type="button" className="cand-btn cand-btn--ghost ops-record-more" onClick={() => onOpenFullEdit(row)} disabled={busy}>Full edit</button>
          <button type="button" className="cand-btn cand-btn--ghost" onClick={onClose} disabled={busy}>Cancel</button>
          <button type="submit" className={`cand-btn cand-btn--primary${!canSubmit ? ' cand-btn--disabled' : ''}`} disabled={busy || !canSubmit} aria-disabled={busy || !canSubmit}>{busy ? 'Saving…' : 'Save status'}</button>
        </footer>
      </form>
    </div>
  )
}
