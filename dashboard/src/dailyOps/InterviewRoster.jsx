import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { shouldActivateRow, isRowActivationKey } from '../utils/rowEdit'
import { createPortal } from 'react-dom'
import { API } from '../config.js'
import { useAuth } from '../context/AuthContext.jsx'
import { useConfirm } from '../context/ConfirmContext.jsx'
import { formatClockTime, formatIstCalendarDay } from '../utils/istTime.js'
import { bookingSourceMeta as sharedBookingSourceMeta } from '../utils/bookingSource.js'
import { addDaysIso, todayIso } from './calendarDates.js'
import { ALL_TIME_RANGE } from './dateRangePresets.js'
import { publishPendingWorkChanged } from './PendingWorksProvider.jsx'
import { SITTING_OUTCOMES, STATUS_OPTIONS, canonicalStatus, countStatusRows, emptyStatusCounts, matchesStatusFilter, statusLabel, statusTone } from './interviewStatuses.js'
import { DarkSelect } from './DarkSelect.jsx'
import { Icon } from '../components/ui/Icon.jsx'
import { CandidateSelectedBadge } from '../candidates/SelectedBadge.jsx'
import { DEFAULT_ROSTER_SORT, sortRosterRows } from './rosterSort.js'
import { rowCompanyName as companyOf } from './companyName.js'
import { whatsappLink } from './whatsappMessage.js'
import { appendFilterValues, describeFilterValues } from './filterParams.js'
import { FeedbackStatusBadge } from './FeedbackStatusBadge.jsx'
import { roundFilterLabel } from './ProfileRoundFilter.jsx'
import { FEEDBACK_OPTIONS, countFeedback, feedbackMeta, filterByFeedback } from './feedbackScale.js'
import { GMAIL_MONITORING_REQUIRED_MESSAGE, fetchMonitoredGmail, requiresMonitoredGmail } from './attendedGmailGate.js'

/** A filter as a list whose identity only changes with its values, so it can
 *  sit in a hook's dependencies. A single string is one value. */
function useFilterList(value) {
  const list = (Array.isArray(value) ? value : [value]).filter(v => typeof v === 'string' && v.trim() !== '')
  const key = list.join('')
  return useMemo(() => list, [key])
}

const ATTENDEES = ['Nikhila', 'Bhavana', 'Tool']

// The rounds the server accepts (VALID_INTERVIEW_ROUNDS). No specified round,
// no status update. Admins may select a valid round and record attendance in
// one edit; the slot PATCH commits the round before the attendance POST.

/**
 * A card's icon (iPhone mockup, 24 Nov): on a phone each value is named by an
 * icon instead of a caption. Hidden from 768px up, so the desktop table is
 * unchanged, and from screen readers, which read the cell's label.
 */
/**
 * WhatsApp beside the candidate's number (owner, 24 Nov): opens a chat with a
 * short message from this card -- name, company and round -- asking for their
 * attendance while Pending, or their result once Attended. A link, so a click
 * never opens the row's Edit dialog. No usable number, no icon.
 */
function WhatsAppLink({ row, status }) {
  const href = whatsappLink({
    name: row.name,
    phone: row.phone,
    company: companyOf(row),
    round: knownRound(row) || (row.booking_type === 'Assessment' ? 'Assessment' : ''),
    status,
  })
  if (!href) return null
  return (
    <a
      className="ops-whatsapp"
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      title={`WhatsApp ${row.name}`}
      aria-label={`WhatsApp ${row.name}`}
      onClick={event => event.stopPropagation()}
    >
      <Icon name="whatsapp" size={15} strokeWidth={1.8} />
    </a>
  )
}

function CardIcon({ name }) {
  return <span className="ops-card-icon" aria-hidden="true"><Icon name={name} size={15} strokeWidth={1.9} /></span>
}

export const ROUND_MISSING_MESSAGE = 'Interview round is missing. Update the round before changing the status.'
// What a handler sees instead: only an admin sets a round, so "update the
// round" sent them to a field they cannot change (11 Dec 2026).
export const ROUND_MISSING_HANDLER_MESSAGE = 'Interview round is missing. Only an admin can set it: ask an admin to set the round, then record the status.'
export const RESUME_MISSING_MESSAGE = 'Resume is missing. Upload the resume before changing the status.'
export const UPCOMING_SECTION_TITLE = 'Upcoming interviews'
export const ENDED_SECTION_TITLE = 'Ended — awaiting status update'
// The page's opening view (11 Dec 2026, owner): Pending Status on top, then
// Upcoming, both at once.
export const PENDING_SECTION_TITLE = 'Pending Status'
export const PENDING_SECTION_EMPTY = 'All statuses are up to date.'
export const UPCOMING_SECTION_EMPTY = 'No upcoming interviews.'
export const ENDED_AWAITING_STATUS = 'awaiting_status'
/** How often an open roster re-reads when nothing has signalled a change. */
export const ROSTER_POLL_MS = 30000
/** A pending sitting whose time has passed (the server's `slot_phase`). */
export function isEndedAwaitingStatus(row) {
  return row?.slot_phase === ENDED_AWAITING_STATUS
}

export const INTERVIEW_ROUNDS = ['L1', 'L2', 'HR', 'Final', 'Screening', 'Assessment']
/** Rounds no longer offered (owner, 24 Nov): L3. An interview that already
 *  says L3 still shows it, and keeps it when saved; nothing new is set to it. */
export const RETIRED_INTERVIEW_ROUNDS = ['L3']

// Bookings that hold a slot but are not interviews (23 Nov): the mail agent
// books career consultations and BGV verification calls too. They are kept,
// and have no interview round, so they are never "Needs Review".
export const NON_INTERVIEW_BOOKING_TYPES = ['Career Consultation', 'BGV Verification']
/**
 * What the invite itself said about the time, beside a booking kept in IST
 * (`interview_time_evidence`, services/interview_timezones.py). Only worth a
 * mark when it adds something: the invite was in another zone, a person
 * confirmed a time written with no zone as IST, or what was booked is not the
 * invite's time in IST. An IST invite booked as read shows nothing.
 */
export function inviteTimeEvidence(row) {
  const ev = row?.interview_time_evidence
  if (!ev || typeof ev !== 'object') return null
  const converted = ev.status === 'converted'
  const confirmed = ev.status === 'confirmed_ist'
  const mismatch = ev.booked_matches_conversion === false
  if (!converted && !confirmed && !mismatch) return null
  const written = String(ev.source_timezone_written || '').replace(/[()]/g, '').trim()
  const labelled = String(ev.source_timezone || '').trim()
  const zone = [written, labelled].find(z => z && z.length <= 10) || (written || labelled ? 'TZ' : '')
  const clocks = [ev.source_start, ev.source_end].filter(Boolean).map(formatClockTime).join(' – ')
  const day = ev.source_date && ev.source_date !== row.date ? `${formatDayLabel(ev.source_date)}, ` : ''
  const invite = clocks ? `${day}${clocks}${written || labelled ? ` ${written || labelled}` : ''}` : ''
  const ist = [ev.ist_start, ev.ist_end].filter(Boolean).map(formatClockTime).join(' – ')
  let title = ''
  if (mismatch) {
    title = converted && ist
      ? `The invite says ${invite}, which is ${ist} IST. The booked time is different: check it.`
      : `The invite says ${invite}. The booked time is different: check it.`
  } else if (converted) {
    title = `The invite says ${invite}. Shown here in IST.`
  } else {
    title = `The invite says ${invite} with no time zone. It was confirmed as IST when booked.`
  }
  return { text: mismatch ? 'Check' : (confirmed ? 'IST ✓' : zone), title, mismatch }
}

export function InviteTimeMark({ row }) {
  const mark = inviteTimeEvidence(row)
  if (!mark) return null
  return (
    <span
      className={`ops-invite-zone${mark.mismatch ? ' ops-invite-zone--warn' : ''}`}
      title={mark.title}
      role="img"
      aria-label={mark.title}
    >{mark.text}</span>
  )
}

export function isNonInterviewBooking(row) {
  return NON_INTERVIEW_BOOKING_TYPES.includes(String(row?.booking_type || '').trim())
}
/** A booking with no interview round by nature: an assessment or a non-interview. */
export function bookingHasNoRound(row) {
  return String(row?.booking_type || '').trim() === 'Assessment' || isNonInterviewBooking(row)
}

/** The Round cell for a booking that is not an interview. */
export function NotAnInterview({ row }) {
  return (
    <span className="ops-round-not-interview" title={`${row.booking_type}: not an interview, so it has no round`}>
      Not an interview
    </span>
  )
}

// A booking whose evidence names no round is "Round not specified" (8 Dec
// 2026; "Needs Review" from 23 Nov): the
// invite, mail alert and screenshot were read and none of them states one, so
// a person has to set it. The old label read as if nobody had looked.
export const ROUND_NEEDS_REVIEW = 'Round not specified'
export const COMPANY_NOT_SPECIFIED = 'Company not specified'

/** The "Round not specified" marker, with what the evidence check found on hover. */
export function RoundNeedsReview({ row }) {
  const reason = String(row?.interview_round_evidence?.reason || '').trim()
  const title = reason
    ? `Round not specified: ${reason}. Open the row to set the round.`
    : "No round is stated in this booking's evidence. Open the row to set the round."
  return <span className="ops-round-missing ops-round-needs-review" title={title}>{ROUND_NEEDS_REVIEW}</span>
}

/** The stored round when it is one the server recognises, else ''. */
export function knownRound(row) {
  const raw = String(row?.interview_round || '').trim()
  return INTERVIEW_ROUNDS.includes(raw) || RETIRED_INTERVIEW_ROUNDS.includes(raw) ? raw : ''
}

function formatRoundChangeAt(iso) {
  const when = new Date(iso)
  if (Number.isNaN(when.getTime())) return iso || ''
  return when.toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', year: 'numeric', hour: 'numeric', minute: '2-digit' })
}


// The feedback scale lives in feedbackScale.js, shared with the Status filter.
export { feedbackMeta }

// A stored legacy feedback value ("positive") is not on the new scale, so the
// dropdown would show the placeholder for it. Offer it as a one-off option so
// an operator editing such a row sees the real stored value rather than a
// blank, without polluting the scale for new records.
function feedbackOptionsFor(current) {
  if (current && !FEEDBACK_OPTIONS.some(o => o.value === current)) {
    const label = current.charAt(0).toUpperCase() + current.slice(1).replace(/_/g, ' ')
    return [...FEEDBACK_OPTIONS, { value: current, label: `${label} (legacy)` }]
  }
  return FEEDBACK_OPTIONS
}

// How long a row the operator just resolved stays hidden from a list of
// unresolved rows that still carries it. Long enough to cover a reader that
// is a moment behind, short enough that it can never look like data loss.
const RESOLVED_SUPPRESSION_MS = 60000

const TECHNOLOGIES = [
  '.NET', 'Angular', 'Automation Testing', 'AWS Admin', 'AWS Cloud', 'AWS DevOps',
  'Azure Admin', 'Azure DevOps', 'Business Analyst', 'Cloud', 'Cloud DevOps',
  'Data Analyst', 'Data Engineer', 'Databricks', 'DevOps', 'ETL', 'Full Stack',
  'Java Backend', 'ML Engineer', 'MERN stack', 'Node JS', 'Oracle Fusion (Func)',
  'Oracle Fusion (Tech Con)', 'Power BI', 'Python', 'React JS', 'Salesforce',
  'SAP BASIS', 'SAP HANA', 'SAP MM', 'SAP Sales', 'ServiceNow', 'Snowflake',
  'SQL', 'Testing',
].sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' }))


// `todayIso` comes from calendarDates.js: the roster, the period presets and
// the date picker all have to name the same day, and a UTC slice does not
// between midnight and 05:30 IST.
function tomorrowIso() {
  return addDaysIso(todayIso(), 1)
}

/** "Mon, 12 Oct"; the year is added when it is not this year ("Thu, 16 Sept 2027").
 *  Without it a 2027 interview read as "16 Sept" and Latest to Oldest looked
 *  as if it put September above October (11 Oct). */
export function formatDayLabel(iso) {
  if (!iso) return '—'
  const day = iso.slice(0, 10)
  return formatIstCalendarDay(day, {
    weekday: 'short',
    year: day.slice(0, 4) !== todayIso().slice(0, 4) ? 'numeric' : undefined,
  }) || iso
}

function resolvedStatus(row) {
  return (row?.interview_attendance_status_resolved || row?.interview_attendance_status || '').trim().toLowerCase()
}


/**
 * One mapping for the roster and the confirmed-slots page.
 *
 * This used to fall back to "Candidate booked" for anything that was not
 * ai_auto_booked, which labelled legacy rows with a source they never
 * recorded. The shared helper reports those as plain "Booked" instead.
 */
function bookingSourceMeta(row) {
  return sharedBookingSourceMeta(row?.interview_booking_source)
}

/**
 * The booking screenshot's thumbnail. Some stored screenshots no longer have
 * their file (proofs lost in the August cutover), and the browser drew its
 * broken-image glyph for them. A file that fails to load shows a plain icon
 * instead, and still opens the viewer, which says what is missing.
 */
function SlotShotThumb({ row, onOpen }) {
  const [failed, setFailed] = useState(false)
  return (
    <button
      type="button"
      className={`ops-slot-shot-thumb${failed ? ' ops-slot-shot-thumb--missing' : ''}`}
      onClick={onOpen}
      title={failed ? `Booking screenshot for ${row.name} could not be loaded` : `View booking screenshot for ${row.name}`}
    >
      {failed
        ? <Icon name="image-off" size={18} />
        : <img src={`${API}${row.slot_screenshot_proof.url}`} alt="" loading="lazy" onError={() => setFailed(true)} />}
      <span>View</span>
    </button>
  )
}

function SlotScreenshotModal({ row, onClose }) {
  const proof = row?.slot_screenshot_proof
  useEffect(() => {
    const closeOnEscape = event => event.key === 'Escape' && onClose()
    document.addEventListener('keydown', closeOnEscape)
    return () => document.removeEventListener('keydown', closeOnEscape)
  }, [onClose])
  if (!proof) return null
  const imageUrl = `${API}${proof.url}`
  return createPortal(
    <div className="ops-slot-shot-modal" role="presentation" onMouseDown={event => event.target === event.currentTarget && onClose()}>
      <section className="ops-slot-shot-modal__panel" role="dialog" aria-modal="true" aria-label={`Booking screenshot for ${row.name}`}>
        <header><div><h2>{row.name}</h2><p>{formatDayLabel(row.date)} · {[row.time, row.time_end].filter(Boolean).map(formatClockTime).join(' – ')}{row.interview_round ? ` · ${row.interview_round}` : ''}</p></div><button type="button" onClick={onClose} aria-label="Close screenshot">&#10005;</button></header>
        <div className="ops-slot-shot-modal__image"><img src={imageUrl} alt={`Interview booking screenshot for ${row.name}`} /></div>
        <footer><span>{proof.original_name || 'Interview invite screenshot'}</span><a href={imageUrl} target="_blank" rel="noopener noreferrer">Open original</a></footer>
      </section>
    </div>,
    document.body,
  )
}

// Row activation (which clicks open Edit) is shared: utils/rowEdit.js.
function SlotEditModal({ row, busy, onClose, onSave, onRemove, canCorrectRound = false, onResumeUploaded }) {
  // No resume, no status change (owner, 29 Nov): a Profile service candidate
  // with no resume stored is uploaded one here, into the candidate's own
  // data (the same route Pending Works uses), before the status can change.
  const [resumeMissing, setResumeMissing] = useState(!!row.resume_missing)
  const [resumeUpload, setResumeUpload] = useState({ state: '', message: '' })
  const [attendee, setAttendee] = useState(row.interview_attendee_resolved || row.interview_attendee || 'Bhavana')
  const [feedback, setFeedback] = useState(row.interview_feedback || '')
  const [date, setDate] = useState(row.date || '')
  const [time, setTime] = useState(row.time || '')
  const [timeEnd, setTimeEnd] = useState(row.time_end || '')
  // The slot modal's NOTES field edits the interview's attendance remark —
  // the exact text the roster NOTES column shows — not a separate slot note.
  const [remarkNote, setRemarkNote] = useState(row.interview_attendance_remark || '')
  // Attendance is changed here, with the slot's other fields (12 Oct): the row
  // only shows it. Starting from the stored outcome, a change asks for exactly
  // what the old "Mark as ..." dialog asked for -- who attended (Attended / Not
  // attended), how it went (Attended), and a note -- and saves in the same Save.
  const storedStatus = canonicalStatus(resolvedStatus(row))
  const [slotStatus, setSlotStatus] = useState(storedStatus)
  const [round, setRound] = useState(() => knownRound(row))
  const [technology, setTechnology] = useState((row.technology || '').trim())
  const [error, setError] = useState('')
  // The remark is part of the attendance record, which only exists once an
  // outcome is logged. With no outcome there is nothing to edit, so the field
  // is shown disabled rather than letting a note be typed that cannot be saved.
  const slotNoteStatus = resolvedStatus(row)
  const statusChanged = slotStatus !== storedStatus
  const changeNeedsAttendee = statusChanged && SITTING_OUTCOMES.includes(slotStatus)
  const changeNeedsFeedback = statusChanged && slotStatus === 'attended'
  const changeNeedsNote = statusChanged && slotStatus !== ''
  const storedRound = knownRound(row)
  // Validate the round currently selected in this form, not the stale value
  // from when the modal opened. The round is persisted before attendance.
  // This also keeps legacy/unknown rounds blocked until corrected by an admin.
  const roundMissing = !round && !bookingHasNoRound(row)
  const canEditNote = !roundMissing && (statusChanged
    ? slotStatus !== ''
    : [...SITTING_OUTCOMES, 'cancelled'].includes(slotNoteStatus))
  // A technical issue is only useful with what went wrong, so the note says so.
  const describesTechnicalIssue = slotStatus === 'technical_issue'
  const notePlaceholder = describesTechnicalIssue ? 'What went wrong, e.g. UltraViewer failed, mic not working, internet dropped' : ''
  // Feedback is a separate, read-only value here; never merged into the remark.
  const slotNoteFeedback = feedbackMeta(row.interview_feedback)
  const noteChanged = canEditNote && remarkNote !== (row.interview_attendance_remark || '')
  // The slot's own fields are saved -- and checked -- only when one of them
  // changed. Recording an outcome or a note on an older row then never asks for
  // an end time it never had, and never rewrites the slot it did not touch.
  // Only an admin sets or corrects the round; the server holds the same rule
  // and records every change.
  const roundLocked = !canCorrectRound
  const slotChanged = date !== (row.date || '') || time !== (row.time || '') || timeEnd !== (row.time_end || '')
    || round !== storedRound || technology !== (row.technology || '').trim()
  const statusBlocked = roundMissing && statusChanged
  const slotFieldsRequired = slotChanged || (!statusChanged && !noteChanged)
  const roundHistory = Array.isArray(row.interview_round_history) ? row.interview_round_history.filter(Boolean) : []
  // Everything a change of outcome needs before it can be saved. Save reads the
  // same predicate it enforces, so a disabled button and a rejected submit can
  // never disagree.
  const feedbackValid = !changeNeedsFeedback || !!feedback
  const noteValid = !changeNeedsNote || !!remarkNote.trim()
  const attendeeValid = !changeNeedsAttendee || !!attendee
  // Profile-wise L2 / HR / Final: Attended needs one of the candidate's Gmail
  // accounts with Monitoring Active (owner, 26 Nov). Asked once per dialog,
  // only when that combination is chosen; one monitored Gmail is enough.
  const gmailGated = statusChanged && requiresMonitoredGmail(row, { status: slotStatus, round })
  const [gmailCheck, setGmailCheck] = useState(null)
  const gmailAsked = useRef(false)
  const mounted = useRef(true)
  useEffect(() => { mounted.current = true; return () => { mounted.current = false } }, [])
  useEffect(() => {
    if (!gmailGated || gmailAsked.current) return
    gmailAsked.current = true
    setGmailCheck({ loading: true })
    fetchMonitoredGmail(API, row.id)
      .then(result => { if (mounted.current) setGmailCheck(result) })
      .catch(err => { if (mounted.current) setGmailCheck({ active: false, error: err.message }) })
  }, [gmailGated, row.id])
  const gmailBlocked = gmailGated && gmailCheck?.active !== true
  const gmailMessage = gmailCheck?.error || GMAIL_MONITORING_REQUIRED_MESSAGE
  const resumeBlocked = resumeMissing && statusChanged
  const canSubmit = attendeeValid && feedbackValid && noteValid && !statusBlocked && !resumeBlocked && !gmailBlocked
  async function uploadResume(file) {
    if (!file || resumeUpload.state === 'uploading') return
    setResumeUpload({ state: 'uploading', message: '' })
    try {
      const body = new FormData()
      body.append('file', file)
      const res = await fetch(`${API}/candidates/${encodeURIComponent(row.id)}/resumes`, { method: 'POST', body, credentials: 'include' })
      const data = await res.json().catch(() => ({}))
      if (!res.ok || data.status !== 'ok') throw new Error(data.message || 'The resume was not uploaded.')
      setResumeMissing(false)
      setResumeUpload({ state: 'done', message: file.name })
      publishPendingWorkChanged()
      onResumeUploaded?.()
    } catch (err) {
      setResumeUpload({ state: 'error', message: err.message || 'The resume was not uploaded.' })
    }
  }
  async function submit(event) {
    event.preventDefault()
    setError('')
    try {
      if (slotFieldsRequired && !technology) { setError('Please select the interview technology.'); return }
      if (statusBlocked) { setError(roundLocked ? ROUND_MISSING_HANDLER_MESSAGE : ROUND_MISSING_MESSAGE); return }
      if (resumeBlocked) { setError(RESUME_MISSING_MESSAGE); return }
      if (gmailBlocked) { setError(gmailMessage); return }
      if (changeNeedsAttendee && !attendee) { setError('Select who attended the interview.'); return }
      if (changeNeedsFeedback && !feedback) { setError('Select how the interview went (Interview feedback).'); return }
      if (changeNeedsNote && !remarkNote.trim()) { setError('Please add a note about the interview.'); return }
      await onSave({
        date, time, time_end: timeEnd, interview_round: round, technology,
        slotChanged,
        // The remark edit rides alongside the slot fields but saves through
        // the attendance endpoint; only sent when it is editable and changed.
        noteRemark: remarkNote,
        noteChanged,
        statusChange: statusChanged ? { status: slotStatus, attendee, feedback: changeNeedsFeedback ? feedback : '' } : null,
      })
      onClose()
    } catch (err) {
      setError(err.message || 'Save failed')
    }
  }
  return (
    <div className="cand-modal-backdrop" onMouseDown={event => event.target === event.currentTarget && onClose()}>
      <form className="cand-modal ops-slot-modal" onSubmit={submit}>
        <header className="cand-modal-header"><div><h3 className="cand-modal-title">Edit interview slot</h3><p className="cand-modal-sub">{row.name}</p></div><button type="button" className="cand-modal-close" onClick={onClose} aria-label="Close">×</button></header>
        <div className="cand-modal-body">
          <><label className="cand-field"><span className="cand-field-label">Date</span><input className="cand-input" type="date" value={date} onChange={event => setDate(event.target.value)} required={slotFieldsRequired} /></label><label className="cand-field"><span className="cand-field-label">Start time</span><input className="cand-input" type="time" value={time} onChange={event => setTime(event.target.value)} required={slotFieldsRequired} /></label><label className="cand-field"><span className="cand-field-label">End time</span><input className="cand-input" type="time" value={timeEnd} onChange={event => setTimeEnd(event.target.value)} required={slotFieldsRequired} /></label><label className="cand-field ops-slot-round-field"><span className="cand-field-label">Interview round</span><select className={`cand-input${roundMissing ? ' ops-slot-round-select--missing' : ''}`} value={round} onChange={event => setRound(event.target.value)} aria-label="Interview round" disabled={roundLocked}><option value="">{storedRound ? 'Select round' : (isNonInterviewBooking(row) ? 'No round (not an interview)' : ROUND_NEEDS_REVIEW)}</option>{RETIRED_INTERVIEW_ROUNDS.includes(storedRound) && <option value={storedRound}>{storedRound}</option>}{INTERVIEW_ROUNDS.map(name => <option key={name} value={name}>{name}</option>)}</select></label><label className="cand-field cand-field--span2"><span className="cand-field-label">Technology *</span><select className="cand-input" value={technology} onChange={event => setTechnology(event.target.value)} required={slotFieldsRequired}><option value="">Select technology</option>{technology && !TECHNOLOGIES.includes(technology) && <option value={technology}>{technology}</option>}{TECHNOLOGIES.map(name => <option key={name} value={name}>{name}</option>)}</select></label><label className="cand-field cand-field--span2"><span className="cand-field-label">Attendance</span><select className="cand-input ops-slot-status-select" value={slotStatus} onChange={event => setSlotStatus(event.target.value)} aria-label="Attendance" disabled={roundMissing} aria-describedby={roundMissing ? 'ops-slot-round-missing' : undefined}>{STATUS_OPTIONS.map(opt => <option key={opt.value || 'pending'} value={opt.value}>{opt.label}</option>)}</select>{roundMissing && <small id="ops-slot-round-missing" className="cand-field-hint ops-slot-round-hint" role="alert">{roundLocked ? ROUND_MISSING_HANDLER_MESSAGE : ROUND_MISSING_MESSAGE}</small>}{statusChanged && !roundMissing && <small className="cand-field-hint">{slotStatus ? `Saving marks this interview "${statusLabel(slotStatus)}".` : 'Saving returns this interview to Pending.'}</small>}{gmailGated && !roundMissing && (gmailCheck?.loading ? <small className="cand-field-hint ops-slot-gmail-hint">Checking the candidate's Gmail monitoring…</small> : gmailBlocked && <small className="cand-field-hint ops-slot-round-hint ops-slot-gmail-hint" role="alert">{gmailMessage}</small>)}</label>{changeNeedsAttendee && <div className="cand-field cand-field--span2"><span className="cand-field-label">Attendee</span><DarkSelect ariaLabel="Attendee (who attended the interview?)" value={attendee} options={ATTENDEES.map(name => ({ value: name, label: name }))} onChange={setAttendee} placeholder="Select attendee" required /></div>}{changeNeedsFeedback ? <div className="cand-field cand-field--span2"><span className="cand-field-label">Interview feedback <span className="cand-field-required-tag">Required</span></span><DarkSelect ariaLabel="Interview feedback" value={feedback} options={feedbackOptionsFor(feedback)} onChange={setFeedback} placeholder="Select feedback" required /></div> : (slotNoteFeedback && !statusChanged && <div className="cand-field cand-field--span2"><span className="cand-field-label">Interview feedback</span><span className={`ops-feedback-pill ops-feedback-pill--${slotNoteFeedback.tone}`} data-feedback={slotNoteFeedback.value} title={`Interview feedback: ${slotNoteFeedback.label}`}>{slotNoteFeedback.label}</span></div>)}<label className="cand-field cand-field--span2"><span className="cand-field-label">Notes{changeNeedsNote && <> <span className="cand-field-required-tag">Required</span></>}</span><input className="cand-input ops-slot-notes-input" value={remarkNote} onChange={event => setRemarkNote(event.target.value)} disabled={!canEditNote} aria-label="Notes" placeholder={canEditNote ? notePlaceholder : 'Available once attendance is recorded'} onFocus={event => { const el = event.target; const end = el.value.length; try { el.setSelectionRange(end, end) } catch { /* non-text inputs */ } }} /></label></>
          {(resumeMissing || resumeUpload.state === 'done') && <div className="cand-field cand-field--span2 ops-slot-resume"><span className="cand-field-label">Resume</span>{resumeUpload.state === 'done' ? <span className="ops-slot-resume__done" role="status">✓ {resumeUpload.message}</span> : <label className="cand-btn cand-btn--sm ops-slot-resume__pick">{resumeUpload.state === 'uploading' ? 'Uploading…' : 'Upload resume'}<input type="file" hidden accept=".pdf,.doc,.docx,application/pdf" aria-label="Upload resume" disabled={resumeUpload.state === 'uploading'} onChange={event => { uploadResume(event.target.files?.[0]); event.target.value = '' }} /></label>}{resumeBlocked && <small className="cand-field-hint ops-slot-round-hint" role="alert">{RESUME_MISSING_MESSAGE}</small>}{resumeUpload.state === 'error' && <small className="cand-field-hint ops-slot-round-hint" role="alert">{resumeUpload.message}</small>}</div>}
          {roundHistory.length > 0 && <div className="cand-field cand-field--span2 ops-slot-round-history"><span className="cand-field-label">Round history</span><ul aria-label="Round history">{roundHistory.slice().reverse().map((entry, index) => <li key={`${entry.at || ''}-${index}`}><strong>{entry.from || 'Not specified'} → {entry.to}</strong> <span>{[entry.by, formatRoundChangeAt(entry.at)].filter(Boolean).join(' · ')}</span></li>)}</ul></div>}
          {error && <p className="admin-error cand-field--span2">{error}</p>}
        </div>
        <footer className="cand-modal-footer">{onRemove && <button type="button" className="cand-btn cand-btn--ghost ops-slot-modal__remove" onClick={() => onRemove(row)} disabled={busy}>Remove slot</button>}<button type="button" className="cand-btn cand-btn--ghost" onClick={onClose} disabled={busy}>Cancel</button><button type="submit" className={`cand-btn cand-btn--primary${!canSubmit ? ' cand-btn--disabled' : ''}`} disabled={busy || !canSubmit} aria-disabled={busy || !canSubmit}>{busy ? 'Saving…' : 'Save changes'}</button></footer>
      </form>
    </div>
  )
}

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
  const [status, setStatus] = useState(initialStatus)
  const [attendee, setAttendee] = useState(row.interview_attendee_resolved || row.interview_attendee || 'Bhavana')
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

export function InterviewRoster({
  variant = 'default',
  focusDay = null,
  onFocusDayApplied,
  dashboardDay,
  onDashboardDayChange,
  dashboardFromDate,
  dashboardToDate,
  dashboardAttendeeFilter = '',
  dashboardRoundFilter = '',
  dashboardTechnologyFilter = '',
  dashboardCandidateSearch = '',
  // The Candidate dropdown's choice. Exact, unlike the search text above.
  dashboardCandidate = '',
  dashboardCandidateTypeFilter = '',
  dashboardStatusFilter = '',
  // The Status filter (interview feedback: Good, Excellent, ...): any of them.
  dashboardFeedbackFilter = '',
  onFeedbackCountsChange,
  dashboardSortOrder = DEFAULT_ROSTER_SORT,
  upcomingOnly = false,
  // The global Pending view: every interview still waiting for an outcome, at
  // any date. It replaces the date range rather than narrowing it.
  unresolvedOnly = false,
  // Daily Ops' Pending Status (11 Dec 2026): every interview whose time has
  // passed with no status recorded, whatever its date. It replaces the range.
  pendingStatusOnly = false,
  // Told how many interviews Pending Status holds, whenever this roster has
  // read that number: Upcoming's payload carries it, Pending Status is it.
  onAwaitingCountChange,
  onRosterMutate,
  onRosterCountsChange,
  // Bumped by the panel's Refresh. The counters are tallied from these rows
  // now, so refreshing the summary alone would leave them on the old numbers.
  refreshNonce = 0,
}) {
  const { role, enabled, reference } = useAuth()
  const { confirm } = useConfirm()
  const canManage = !enabled || role === 'admin' || role === 'handler'
  const canEditAttendee = !enabled || role === 'admin'
  const handlerView = role === 'handler' && !!reference?.trim()
  const isDashboard = variant === 'dashboard'
  const hasRange = isDashboard && dashboardFromDate && dashboardToDate
  const isSingleDayRange = hasRange && dashboardFromDate === dashboardToDate

  const [localDay, setLocalDay] = useState(todayIso())
  const day = isDashboard ? (dashboardDay ?? localDay) : localDay
  const setDay = isDashboard ? (onDashboardDayChange ?? setLocalDay) : setLocalDay

  const [rows, setRows] = useState([])
  // A counter per status, from the same list the tabs read. Naming three of
  // them here left the dashboard showing 0 for Cancelled, Rescheduled and
  // Re-Service in the window before the global summary arrives -- and for good
  // if that request fails.
  const [counts, setCounts] = useState(() => emptyStatusCounts())
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [busyId, setBusyId] = useState(null)
  const [editing, setEditing] = useState(null)
  // Whole-row activation opens the row's Edit dialog directly (12 Oct: the
  // three-dot Actions button, its column and the one-item menu in between are
  // gone). A click on a control inside the row -- screenshot View, the
  // attendance select, any button or input -- keeps its own behaviour, and so
  // does a text selection being made. A click that only bubbled through React
  // from a portal (a dialog on document.body) is not a click on the row.
  const openRowEdit = useCallback(row => setEditing({ row }), [])
  const activateRow = useCallback((row, event) => {
    if (shouldActivateRow(event)) openRowEdit(row)
  }, [openRowEdit])
  // Enter / Space open Edit when the row itself has focus; keys aimed at a
  // control inside the row are left to that control.
  const activateRowByKey = useCallback((row, event) => {
    if (!isRowActivationKey(event)) return
    event.preventDefault()
    openRowEdit(row)
  }, [openRowEdit])
  const [screenshotRow, setScreenshotRow] = useState(null)
  // Record status (Phase 2, F5): the row and the outcome its button chose.
  const [recording, setRecording] = useState(null)
  const [attendeeFilter, setAttendeeFilter] = useState('')
  const [candidateFilter, setCandidateFilter] = useState('')
  const [channelFilter, setChannelFilter] = useState('')
  const [candidateOptions, setCandidateOptions] = useState([])

  const rosterCountsRef = useRef(onRosterCountsChange)
  rosterCountsRef.current = onRosterCountsChange
  const feedbackCountsRef = useRef(onFeedbackCountsChange)
  feedbackCountsRef.current = onFeedbackCountsChange
  const awaitingCountRef = useRef(onAwaitingCountChange)
  awaitingCountRef.current = onAwaitingCountChange
  // The last Pending Status count read, so a save in Upcoming can still hand
  // the sidebar the whole number (upcoming + ended) without a fetch.
  const lastAwaitingCount = useRef(null)
  // Whether the server narrowed the rows (search, attendee, ...): then they
  // are not the whole unresolved set, and the sidebar must count for itself.
  const serverFiltered = useRef(false)

  // Pending and All unresolved list rows *because* they have no outcome, so
  // recording one takes the row off the list. Waiting for a reload to say so
  // is not good enough: a poll whose request left before the write answers
  // after it, with the row still in it, and the row reappears seconds after
  // the operator watched it go — indistinguishable from the update being lost.
  // The save is authoritative for the row it wrote, so the row goes at once
  // and stays gone while any lagging reader still carries it.
  //
  // Bounded in time, because suppression is a claim about a request in flight,
  // not about the data: if the row is still coming back a minute later then
  // something else is true and the screen should show it rather than hide it.
  const resolvedHere = useRef(new Map())
  // What the roster last told the sidebar. The five-second refresh used to
  // announce every load, changed or not, and each announcement made the
  // Pending Works and Slot Booking badges re-read the server: three requests
  // every five seconds for one open Daily Ops tab.
  const lastAnnounced = useRef('')
  const pendingOnlyView = unresolvedOnly || upcomingOnly || pendingStatusOnly
  // The opening view (11 Dec 2026): what has ended with no status, then what
  // is still to come, read together and shown as two sections.
  const combinedView = upcomingOnly && !unresolvedOnly && !pendingStatusOnly

  /** Rows the operator resolved a moment ago and the server has not caught up on. */
  function stillSuppressed(row) {
    const at = resolvedHere.current.get(row?.id)
    return at !== undefined && Date.now() - at < RESOLVED_SUPPRESSION_MS
  }

  /** Put a set of rows on screen: one place that filters, counts and announces.
   *
   *  Every counter is tallied from the rows actually shown, so the tabs above
   *  the table and the sidebar badge cannot drift from it.
   */
  const applyRoster = useCallback((nextRows, { fromServer = true, awaitingCount } = {}) => {
    const suppress = pendingOnlyView && resolvedHere.current.size > 0
    const visible = suppress ? nextRows.filter(row => !stillSuppressed(row)) : nextRows
    if (fromServer && resolvedHere.current.size) {
      // Forgotten as soon as the server agrees, or once the window is up.
      // Only a payload can settle that: the local list this same save just
      // filtered the row out of says nothing about what the server holds, and
      // reading it as agreement would drop the guard before the first reload.
      const present = new Set(nextRows.map(row => row.id))
      for (const [id, at] of [...resolvedHere.current]) {
        if (!present.has(id) || Date.now() - at >= RESOLVED_SUPPRESSION_MS) resolvedHere.current.delete(id)
      }
    }
    setRows(visible)
    // The top counters are tallied from the rows on screen (below, after the
    // Status filter). The sidebar's Pending badge is not about that filter: it
    // takes every loaded row, so ticking "Good" cannot announce 0 pending.
    const totalPending = countStatusRows(visible, resolvedStatus).pending_count
    // Pending Status is its rows, and in the opening view its section's rows.
    // Either way the button beside Today hears it now, a save included.
    if (pendingStatusOnly) lastAwaitingCount.current = visible.length
    else if (combinedView) lastAwaitingCount.current = visible.filter(isEndedAwaitingStatus).length
    else if (upcomingOnly && Number.isFinite(awaitingCount)) lastAwaitingCount.current = awaitingCount
    if ((pendingStatusOnly || upcomingOnly) && lastAwaitingCount.current !== null) {
      awaitingCountRef.current?.(lastAwaitingCount.current)
    }
    // The sidebar badge counts every interview still waiting for a status:
    // still to come, or ended, at any date (11 Dec 2026). Unfiltered, the
    // opening view holds both halves, so its own pending rows are the number.
    // Any other view holds a different set -- one day, ended only, or
    // narrowed by a search -- and asks the badge to re-read instead of
    // handing it a number that would be wrong.
    const badgeCount = combinedView && !serverFiltered.current
      ? totalPending
      : upcomingOnly && !serverFiltered.current && lastAwaitingCount.current !== null
        ? totalPending + lastAwaitingCount.current
        : undefined
    const announcement = [
      unresolvedOnly ? 'unresolved' : pendingStatusOnly ? 'pending-status' : 'pending',
      totalPending,
      badgeCount ?? '',
      visible.map(row => `${row.id}:${row.interview_attendance_status || ''}:${row.date || ''}:${row.time || ''}`).join(','),
    ].join('|')
    if (announcement === lastAnnounced.current) return
    const firstRead = lastAnnounced.current === ''
    lastAnnounced.current = announcement
    publishPendingWorkChanged(badgeCount, { firstRead })
  }, [unresolvedOnly, upcomingOnly, pendingStatusOnly, pendingOnlyView, combinedView])

  // Each filter is a list (several values = any of them); a plain string from
  // an older caller is one value.
  const effectiveAttendee = useFilterList(isDashboard ? dashboardAttendeeFilter : attendeeFilter)
  // A chosen candidate goes as `candidate` (each person, exactly); only typed
  // text goes as `search`, which matches any word of it.
  const effectiveSearch = isDashboard ? dashboardCandidateSearch : ''
  const effectiveCandidate = useFilterList(isDashboard ? dashboardCandidate : candidateFilter)
  const effectiveChannel = isDashboard ? dashboardCandidateTypeFilter : channelFilter
  const effectiveRound = useFilterList(isDashboard ? dashboardRoundFilter : '')
  const effectiveTechnology = useFilterList(isDashboard ? dashboardTechnologyFilter : '')
  const effectiveFeedback = useFilterList(isDashboard ? dashboardFeedbackFilter : '')
  serverFiltered.current = Boolean(
    effectiveAttendee.length || effectiveCandidate.length || effectiveSearch.trim()
    || effectiveChannel || effectiveRound.length || effectiveTechnology.length,
  )

  // The Status filter works on the rows already loaded, so a tick applies at
  // once with no request. `rows` stays the whole loaded set (saves update it);
  // `shownRows` is what the table draws and the counters count.
  const shownRows = useMemo(() => filterByFeedback(rows, effectiveFeedback), [rows, effectiveFeedback])

  useEffect(() => {
    // Counted from the rows shown rather than read off the payload: the top
    // counter and the sidebar badge disagreed with the table and with each
    // other because all three measured different things.
    const nextCounts = countStatusRows(shownRows, resolvedStatus)
    setCounts(nextCounts)
    // `settled`: these rows are a finished read, not the ones on screen while
    // a first or view-changing read is still out.
    rosterCountsRef.current?.(nextCounts, { isUpcomingView: upcomingOnly, settled: !loading })
  }, [shownRows, upcomingOnly, loading])

  useEffect(() => {
    // The Status menu's counts: every loaded row, before the Status filter,
    // so a value's count does not drop to 0 the moment another is ticked.
    feedbackCountsRef.current?.(countFeedback(rows))
  }, [rows])

  const load = useCallback(async ({ silent = false } = {}) => {
    if (!silent) setLoading(true)
    try {
      const params = new URLSearchParams()
      let url = `${API}/candidates/interviews/daily`
      if (unresolvedOnly || pendingStatusOnly) {
        // Asks for the whole span explicitly, so the request says what it
        // reads even though the server ignores the range for these views.
        url = `${API}/candidates/interviews/monitor`
        params.set('from', ALL_TIME_RANGE.from)
        params.set('to', ALL_TIME_RANGE.to)
      } else if (hasRange && !isSingleDayRange) {
        url = `${API}/candidates/interviews/monitor`
        params.set('from', dashboardFromDate)
        params.set('to', dashboardToDate)
      } else {
        params.set('date', hasRange ? dashboardFromDate : day)
      }
      appendFilterValues(params, 'attendee', effectiveAttendee)
      appendFilterValues(params, 'candidate', effectiveCandidate)
      const search = effectiveSearch.trim()
      if (search) params.set('search', search)
      if (effectiveChannel) params.set('channel', effectiveChannel)
      appendFilterValues(params, 'round', effectiveRound)
      appendFilterValues(params, 'technology', effectiveTechnology)
      const read = async query => {
        const res = await fetch(`${url}?${query}`, { credentials: 'include', cache: 'no-store' })
        if (!(res.headers.get('content-type') || '').includes('application/json')) {
          throw new Error(`Server returned ${res.status} — hard refresh and try again`)
        }
        const data = await res.json()
        if (!res.ok || data.status !== 'ok') {
          throw new Error(data.message || data.detail || `Failed to load roster (${res.status})`)
        }
        return data
      }
      if (combinedView) {
        // Both halves of the opening view, read at once under the same
        // filters: ended with no status (any date), then still to come.
        const ended = new URLSearchParams(params)
        ended.set('from', ALL_TIME_RANGE.from)
        ended.set('to', ALL_TIME_RANGE.to)
        ended.set('pending_status', 'true')
        params.set('upcoming_only', 'true')
        const [endedData, upcomingData] = await Promise.all([read(ended), read(params)])
        const endedRows = (endedData.interviews || []).map(row => ({ ...row, slot_phase: ENDED_AWAITING_STATUS }))
        // A sitting that ended between the two reads is in both: it has ended.
        const endedIds = new Set(endedRows.map(row => row.id))
        const upcomingRows = (upcomingData.interviews || []).filter(row => !endedIds.has(row.id))
        applyRoster([...endedRows, ...upcomingRows])
        setError('')
        return
      }
      if (unresolvedOnly) params.set('unresolved_only', 'true')
      else if (pendingStatusOnly) params.set('pending_status', 'true')
      else if (upcomingOnly) params.set('upcoming_only', 'true')

      const data = await read(params)
      applyRoster(data.interviews || [], { awaitingCount: Number(data.awaiting_count) })
      setError('')
    } catch (err) {
      if (!silent) {
        setError(err.message || 'Failed to load')
        setRows([])
      }
    } finally {
      if (!silent) setLoading(false)
    }
  }, [
    day,
    dashboardFromDate,
    dashboardToDate,
    effectiveAttendee,
    effectiveSearch,
    effectiveCandidate,
    effectiveChannel,
    effectiveRound,
    effectiveTechnology,
    hasRange,
    isSingleDayRange,
    upcomingOnly,
    unresolvedOnly,
    pendingStatusOnly,
    combinedView,
    applyRoster,
  ])

  const loadCandidateOptions = useCallback(async () => {
    if (hasRange) return
    try {
      const params = new URLSearchParams({ from: day, to: day })
      if (attendeeFilter) params.set('attendee', attendeeFilter)
      if (channelFilter) params.set('channel', channelFilter)
      const res = await fetch(`${API}/candidates/interviews/filter-options?${params}`, { credentials: 'include' })
      if (!(res.headers.get('content-type') || '').includes('application/json')) return
      const data = await res.json()
      if (!res.ok || data.status !== 'ok') return
      setCandidateOptions(data.options || [])
    } catch {
      setCandidateOptions([])
    }
  }, [day, attendeeFilter, channelFilter, hasRange])

  useEffect(() => { load() }, [load, refreshNonce])
  useEffect(() => {
    const refresh = () => load({ silent: true })
    window.addEventListener('teleautomation:slot-booking-updated', refresh)
    return () => window.removeEventListener('teleautomation:slot-booking-updated', refresh)
  }, [load])
  useEffect(() => {
    // Every 30 seconds while someone can see it (Phase 2, F7: it was every
    // 5, two reads each, 24 requests a minute per open tab). What changes the
    // roster still shows at once: a booking, reschedule or cancellation over
    // the live mail events (above), this tab's own saves, and coming back to
    // the tab or the window. A hidden tab waits and catches up when shown.
    const timer = setInterval(() => { if (!document.hidden) load({ silent: true }) }, ROSTER_POLL_MS)
    const onVisible = () => { if (!document.hidden) load({ silent: true }) }
    document.addEventListener('visibilitychange', onVisible)
    window.addEventListener('focus', onVisible)
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', onVisible)
      window.removeEventListener('focus', onVisible)
    }
  }, [load])
  useEffect(() => { loadCandidateOptions() }, [loadCandidateOptions])
  useEffect(() => {
    if (focusDay) {
      setDay(focusDay.slice(0, 10))
      onFocusDayApplied?.()
    }
  }, [focusDay, onFocusDayApplied, setDay])

  // The roster's own reload plus the signal the sidebar badge listens for:
  // marking attendance changes the pending count, and the provider behind that
  // badge otherwise polls on a two-minute timer.
  function notifyRosterChanged() {
    onRosterMutate?.()
    publishPendingWorkChanged()
  }

  /** Show the outcome the operator just recorded, before any reload says so.
   *
   *  On a list of rows that have no outcome, recording one removes the row and
   *  drops the count by one there and then. On a dated list, where the row
   *  stays, its status changes in place. Either way nothing on screen waits
   *  for the next fetch, and a reload that still disagrees does not undo it.
   */
  /** The table shows the new round as soon as it saves, before any reload. */
  function applySavedRound(rowId, candidate, round) {
    setRows(list => list.map(row => row.id === rowId
      ? { ...row, interview_round: candidate?.interview_round || round, interview_round_history: candidate?.interview_round_history || row.interview_round_history }
      : row))
  }

  function applySavedStatus(rowId, status) {
    const leaves = Boolean(status) && pendingOnlyView
    if (leaves) resolvedHere.current.set(rowId, Date.now())
    const updated = list => leaves
      ? list.filter(row => row.id !== rowId)
      : list.map(row => row.id === rowId
        ? { ...row, interview_attendance_status: status, interview_attendance_status_resolved: status }
        : row)
    applyRoster(updated(rows), { fromServer: false })
  }

  // Edit interview slot: the slot fields (date/time/round/technology) save via
  // the slot PATCH, sent only when one of them changed; the attendance outcome
  // and the NOTES field (the attendance remark) save through the attendance
  // endpoint. A note alone re-sends the current status so only the remark
  // changes — feedback and attendee are left untouched (not sent).
  async function saveSlotAndNote(row, values) {
    const { noteRemark, noteChanged, statusChange, slotChanged, ...slotValues } = values
    setBusyId(row.id)
    try {
      // Check the effective round, including a valid selection made in this
      // edit. PATCH runs before POST so the backend still rejects any status
      // update if that round has not actually been saved.
      const effectiveRound = slotChanged ? slotValues.interview_round : row.interview_round
      if ((statusChange || noteChanged) && !knownRound({ interview_round: effectiveRound }) && !bookingHasNoRound(row)) throw new Error(ROUND_MISSING_MESSAGE)
      if (slotChanged) {
        const res = await fetch(`${API}/candidates/interviews/slots/${row.id}`, {
          method: 'PATCH', credentials: 'include', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(slotValues),
        })
        const data = await res.json()
        if (!res.ok || data.status !== 'ok') throw new Error(data.message || 'Update failed')
        if (slotValues.interview_round) applySavedRound(row.id, data.candidate, slotValues.interview_round)
      }
      if (statusChange) {
        // The same request the row's attendance dropdown used to send: the
        // attendee for Attended / Not attended, the feedback (empty unless
        // Attended), the note as the remark.
        const status = statusChange.status || ''
        const body = { status, remark: (noteRemark || '').trim() || row.interview_attendance_remark || '' }
        if (SITTING_OUTCOMES.includes(status)) {
          body.attendee = statusChange.attendee || row.interview_attendee_resolved || row.interview_attendee || 'Bhavana'
        }
        if (status) body.feedback = statusChange.feedback || ''
        const sres = await fetch(`${API}/candidates/${row.id}/interview-attendance`, {
          method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
        })
        const sdata = await sres.json()
        if (!sres.ok || sdata.status !== 'ok') throw new Error(sdata.message || 'Attendance update failed')
        applySavedStatus(row.id, status)
      } else if (noteChanged) {
        const currentStatus = resolvedStatus(row)
        const body = { status: currentStatus, remark: (noteRemark || '').trim() }
        // feedback and attendee are intentionally omitted so the server
        // preserves them; the remark is the only field this edit changes.
        const ares = await fetch(`${API}/candidates/${row.id}/interview-attendance`, {
          method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
        })
        const adata = await ares.json()
        if (!ares.ok || adata.status !== 'ok') throw new Error(adata.message || 'Note update failed')
      }
      setEditing(null)
      await load({ silent: true })
      notifyRosterChanged()
    } finally { setBusyId(null) }
  }

  async function removeSlot(row) {
    const ok = await confirm({
      title: 'Remove interview slot?',
      message: `Remove slot for ${row.name}? The candidate record stays in Candidates.`,
      confirmLabel: 'Remove',
      variant: 'danger',
    })
    if (!ok) return
    setBusyId(row.id)
    setError('')
    try {
      const res = await fetch(`${API}/candidates/interviews/slots/${row.id}`, { method: 'DELETE', credentials: 'include' })
      const data = await res.json()
      if (!res.ok || data.status !== 'ok') throw new Error(data.message || 'Remove failed')
      await load({ silent: true })
      notifyRosterChanged()
    } catch (err) { setError(err.message || 'Remove failed') } finally { setBusyId(null) }
  }

  const title = isDashboard
    ? (hasRange && dashboardFromDate !== dashboardToDate
      ? `${formatDayLabel(dashboardFromDate)} – ${formatDayLabel(dashboardToDate)}`
      : formatDayLabel(dashboardFromDate || day))
    : "Today's interview roster"

  // An empty table has to name the day it is empty for, or a date picked in
  // the calendar and a date the roster is actually showing look the same.
  const activeFilterLabels = [
    effectiveAttendee.length > 0 && `attendee ${describeFilterValues(effectiveAttendee)}`,
    effectiveChannel === 'round_wise' && 'round-wise bookings',
    (effectiveChannel === 'profile' || effectiveChannel === 'profile_service') && 'profile-wise bookings',
    effectiveRound.length > 0 && `round ${describeFilterValues(effectiveRound.map(roundFilterLabel))}`,
    effectiveTechnology.length > 0 && `profile ${describeFilterValues(effectiveTechnology)}`,
    effectiveCandidate.length > 0 && `candidate ${describeFilterValues(effectiveCandidate)}`,
    effectiveFeedback.length > 0 && `status ${describeFilterValues(effectiveFeedback.map(v => feedbackMeta(v)?.label || v))}`,
    effectiveSearch.trim() && `search "${effectiveSearch.trim()}"`,
  ].filter(Boolean)
  // This list is not about a date, so an empty one must not name one.
  const emptyHeadline = unresolvedOnly
    ? 'Nothing is waiting for a status update'
    : pendingStatusOnly
      ? 'No ended interview is waiting for a status update'
      : upcomingOnly
        ? 'No upcoming interviews'
        : hasRange && dashboardFromDate !== dashboardToDate
      ? `No interviews between ${formatDayLabel(dashboardFromDate)} and ${formatDayLabel(dashboardToDate)}`
      : `No interviews on ${formatDayLabel(dashboardFromDate || day)}`
  const emptyHint = activeFilterLabels.length
    ? `Nothing matches ${activeFilterLabels.join(' · ')} — clear the filters${unresolvedOnly || pendingStatusOnly ? '.' : ', or pick another date.'}`
    : unresolvedOnly
      ? 'Every interview on record has an outcome against it.'
      : pendingStatusOnly
        ? 'Every interview that has ended has a status recorded. Click Pending Status again to see upcoming interviews too.'
        : 'Pick another date in the calendar, or switch the period above.'

  // No Attendee column (owner, 29 Nov 2026): on the phone card and the
  // desktop table alike. The attendee filter still narrows the roster.
  const showAttendeeColumn = false

  // Upcoming and Pending Status are titled sections (8 Dec 2026): what is
  // still to come, and what has ended with no attendance or outcome recorded.
  const statusRows = shownRows.filter(row => matchesStatusFilter(resolvedStatus(row), dashboardStatusFilter))
  const columnCount = 9 + (showAttendeeColumn ? 1 : 0)
  // 11 Dec 2026 (owner): the page opens on both sections at once, Pending
  // Status first and Upcoming straight under it, each with its own count and
  // a one-line message when it is empty. The Pending Status button beside
  // Today narrows the page to the ended ones; a second click brings both back.
  // Narrowed by a filter, an empty section says which, rather than claiming
  // everything is up to date.
  const narrowedHint = activeFilterLabels.length
    ? `Nothing matches ${activeFilterLabels.join(' · ')}.`
    : dashboardStatusFilter ? 'Nothing here matches the filters.' : ''
  const endedRows = statusRows.filter(isEndedAwaitingStatus)
  const rosterSections = combinedView
    ? [
        { key: 'ended', title: PENDING_SECTION_TITLE, empty: narrowedHint || PENDING_SECTION_EMPTY,
          // One line on a phone: the rows carry their own Attended / Not attended.
          hint: 'Ended interviews waiting for an attendance status.',
          rows: endedRows },
        // Named once: when both are empty, the second does not repeat it.
        { key: 'upcoming', title: UPCOMING_SECTION_TITLE,
          empty: narrowedHint ? (endedRows.length ? narrowedHint : 'Nothing matches the same filters.') : UPCOMING_SECTION_EMPTY,
          rows: statusRows.filter(row => !isEndedAwaitingStatus(row)) },
      ]
    : pendingStatusOnly && !unresolvedOnly
      ? [{ key: 'ended', title: ENDED_SECTION_TITLE, empty: 'Every ended interview has its status recorded.',
           hint: 'The interview time has passed and no attendance or outcome is recorded. Open a row to record it.',
           rows: statusRows }]
      : upcomingOnly && !unresolvedOnly
        ? [{ key: 'upcoming', title: UPCOMING_SECTION_TITLE, empty: 'No upcoming interviews', rows: statusRows }]
        : [{ key: 'all', title: '', rows: statusRows }]

  const scopeHint = handlerView
    ? `${reference} — your interview roster`
    : effectiveAttendee.length
      ? `Attendee: ${effectiveAttendee.join(', ')}`
      : 'All Referrers'

  return (
    <section className={isDashboard ? 'ops-dash-roster' : 'admin-card admin-card--full ops-interview-roster'}>
      {!isDashboard && (
      <header className="ops-checklist-header">
        <>
            <div>
              <h2>{title}</h2>
              <p className="admin-hint">
                <strong>{scopeHint}</strong> · <strong>{formatDayLabel(day)}</strong>
                {' · '}<strong>{counts.attended_count}</strong> attended · <strong>{counts.count}</strong> scheduled
              </p>
            </div>
            <div className="ops-checklist-header-actions">
              <input
                className="cand-input ops-checklist-date"
                type="date"
                value={day}
                onChange={e => setDay(e.target.value)}
                aria-label="Interview day"
              />
              <select
                className="cand-input ops-checklist-ref-select"
                value={attendeeFilter}
                onChange={e => setAttendeeFilter(e.target.value)}
                aria-label="Filter by attendee"
              >
                <option value="">All attendees</option>
                {ATTENDEES.map(name => <option key={name} value={name}>{name}</option>)}
              </select>
              <select
                className="cand-input ops-checklist-ref-select"
                value={candidateFilter}
                onChange={e => setCandidateFilter(e.target.value)}
                aria-label="Filter by candidate name"
              >
                <option value="">All candidates</option>
                {candidateOptions.map(({ value, label }) => (
                  <option key={value} value={value}>{label}</option>
                ))}
              </select>
              {canManage && (
                <>
                  <button type="button" className="btn btn--primary btn--sm" onClick={() => setDay(tomorrowIso())}>
                    + Add slot for tomorrow
                  </button>
                </>
              )}
              <button type="button" className="btn btn--ghost btn--sm" onClick={() => load()}>Refresh</button>
            </div>
          </>
      </header>
      )}

      {error && <p className="admin-error" role="alert">{error}</p>}

      {loading && shownRows.length === 0 ? (
        <p className="ops-checklist-empty">Loading interview roster…</p>
      ) : shownRows.length === 0 && !combinedView ? (
        <div className="ops-checklist-empty ops-roster-empty" role="status">
          <strong>{emptyHeadline}</strong>
          <span>{emptyHint}</span>
        </div>
      ) : (
        <div className={`ops-interview-table-wrap ta-table-responsive ta-table-responsive--cards${isDashboard ? ' ops-dash-table-wrap' : ' ops-interview-table-wrap--bounded'}`}>
          <div className="ta-table-responsive__scroll">
            <table className={`ops-interview-table${isDashboard ? ' ops-dash-table ops-dash-table--v3' : ''}`}>
          {/* The table is fixed-layout, so without these every column got an
              equal share: Status as wide as Candidate, Actions as wide as Time.
              One <col> per <th>, in the same order and under the same
              conditions, so the two cannot drift apart. */}
          <colgroup>
            <col className="ops-col ops-col--date" />
            <col className="ops-col ops-col--time" />
            <col className="ops-col ops-col--candidate" />
            <col className="ops-col ops-col--company" />
            <col className="ops-col ops-col--tech" />
            <col className="ops-col ops-col--round" />
            {showAttendeeColumn && <col className="ops-col ops-col--attendee" />}
            <col className="ops-col ops-col--attendance" />
            <col className="ops-col ops-col--screenshot" />
            <col className="ops-col ops-col--status" />
          </colgroup>
          <thead>
            <tr>
              <th>Date</th>
              <th>Time</th>
              <th>Candidate</th>
              <th>Company</th>
              <th>Technology</th>
              <th>Round</th>
              {showAttendeeColumn && <th>Attendee</th>}
              <th>Attendance</th>
              <th>Screenshot</th>
              <th>Status</th>
            </tr>
          </thead>
          {rosterSections.map(section => (
          <tbody key={section.key} className={section.title ? `ops-roster-section ops-roster-section--${section.key}` : undefined}>
            {section.title && (
              <tr className="ops-roster-section-head">
                <th colSpan={columnCount} scope="colgroup">
                  <span className="ops-roster-section-title">{section.title}</span>
                  <span className="ops-roster-section-count">{section.rows.length}</span>
                  {section.hint && section.rows.length > 0 && <span className="ops-roster-section-hint">{section.hint}</span>}
                </th>
              </tr>
            )}
            {section.title && section.rows.length === 0 && (
              <tr className="ops-roster-section-empty"><td colSpan={columnCount}>{section.empty}</td></tr>
            )}
            {sortRosterRows(section.rows, dashboardSortOrder).map(row => {
              const status = resolvedStatus(row)
              const bookingSource = bookingSourceMeta(row)
              return (
                <tr
                  key={row.id}
                  className={`ops-interview-row ops-interview-row--${statusTone(status)}${canManage ? ' ops-interview-row--actionable' : ''}`}
                  {...(canManage ? {
                    onClick: event => activateRow(row, event),
                    onKeyDown: event => activateRowByKey(row, event),
                    tabIndex: 0,
                    'aria-haspopup': 'dialog',
                    'aria-label': `${row.name} — interview row, press Enter to edit`,
                  } : {})}
                >
                  <td data-label="Date" className="ops-interview-date">
                    <CardIcon name="calendar" />
                    {formatDayLabel(row.date)}
                  </td>
                  <td data-label="Time" className="ops-interview-time">
                    {[row.time, row.time_end].filter(Boolean).map(formatClockTime).join(' – ') || '—'}
                    <InviteTimeMark row={row} />
                  </td>
                  <td data-label="Candidate">
                    {/* Name and number are one thing to read, so they are one
                        box to lay out: on a phone they stay together and the
                        booking-source chip wraps under them instead of being
                        squeezed onto their line. `display:contents` keeps this
                        wrapper out of the desktop's layout entirely. */}
                    <span className="ops-interview-identity">
                      <strong title={row.name}>{row.name}</strong>
                      <CandidateSelectedBadge row={row} />
                      {row.phone && <span className="ops-interview-phone">{row.phone}</span>}
                      <WhatsAppLink row={row} status={status} />
                    </span>
                    {/* Every row said "Candidate booked" on a line of its own.
                        The source is still here, as a small chip that names it
                        on hover and to a screen reader; AI bookings keep a
                        visible "AI" because they are the ones worth noticing.
                        A row with no recorded source shows nothing: "Booked"
                        told nobody anything a roster row does not. */}
                    {bookingSource.known && (
                      <span
                        className={`ops-booking-source ops-booking-source--${bookingSource.tone}`}
                        title={`${bookingSource.label}: ${bookingSource.title}`}
                        role="img"
                        aria-label={bookingSource.label}
                      >
                        <Icon name={bookingSource.tone === 'auto' ? 'sparkles' : 'user-check'} size={11} strokeWidth={2.2} />
                        {bookingSource.tone === 'auto' && <span className="ops-booking-source__text" aria-hidden="true">AI</span>}
                      </span>
                    )}
                    {/* One interview held twice, as the server's one booking
                        rule decides it (12 Oct): same invite, or nothing that
                        tells the two apart. Different interviews at one hour
                        are not flagged. */}
                    {row.duplicate_count > 1 && (
                      <span
                        className="ops-same-slot ops-duplicate-booking"
                        title={`This interview is booked ${row.duplicate_count} times (the same invitation). Keep one and cancel the other${row.duplicate_count > 2 ? 's' : ''}.`}
                      >
                        Duplicate ×{row.duplicate_count}
                      </span>
                    )}
                    {/* An assessment holds a roster slot like an interview
                        but is a test the candidate sits alone, inside a
                        window. The row has to say which it is. */}
                    {row.booking_type === 'Assessment' && (
                      <span
                        className="ops-booking-type ops-booking-type--assessment"
                        title="Online assessment, booked inside the window the invitation allowed"
                      >
                        Assessment
                      </span>
                        )}
                    {isNonInterviewBooking(row) && (
                      <span
                        className="ops-booking-type ops-booking-type--non-interview"
                        title={`${row.booking_type}: booked from its invitation, not an interview`}
                      >
                        {row.booking_type}
                      </span>
                    )}
                      </td>
                      <td data-label="Company" className="ops-interview-company">
                        <CardIcon name="building" />
                        {/* The company's name and nothing else (19 Oct): the role
                            line under it was the invite's subject, which carries
                            the candidate's name and the job title. */}
                        {companyOf(row)
                          ? <span className="ops-interview-company__name" title={companyOf(row)}>{companyOf(row)}</span>
                          : <span className="ops-interview-company__none" title="The interview's original email and invite do not name the employer." aria-label={COMPANY_NOT_SPECIFIED}>{COMPANY_NOT_SPECIFIED}</span>}
                      </td>
                      <td data-label="Technology"><CardIcon name="layers" />{row.technology || '—'}</td>
                      <td data-label="Round"><CardIcon name="list" />{knownRound(row) || (row.booking_type === 'Assessment' ? 'Assessment' : isNonInterviewBooking(row) ? <NotAnInterview row={row} /> : <RoundNeedsReview row={row} />)}</td>
                      {showAttendeeColumn && (
                        <td data-label="Attendee"><CardIcon name="user" />{row.interview_attendee_resolved || row.interview_attendee || 'Bhavana'}</td>
                      )}
                      <td data-label="Attendance" className="ops-interview-attendance-cell">
                        {/* Read-only here (12 Oct): the outcome is changed in the
                            row's Edit dialog, with the note it needs. */}
                        <span className={`ops-attendance-status ops-attendance-status--${statusTone(status)}`} aria-label={`Attendance: ${statusLabel(status)}`}>{statusLabel(status)}</span>
                        {/* Phase 2 (F5): an interview waiting for its status
                            is marked from here, through Record status. */}
                        {canManage && isEndedAwaitingStatus(row) && !status && (
                          <span className="ops-quick-status" role="group" aria-label={`Record attendance for ${row.name}`}>
                            <button type="button" className="ops-quick-status__btn ops-quick-status__btn--attended" title="Attended" aria-label={`Mark ${row.name} attended`} onClick={() => setRecording({ row, status: 'attended' })}>
                              <Icon name="check" size={15} strokeWidth={2.4} /><span className="ops-quick-status__text">Attended</span>
                            </button>
                            <button type="button" className="ops-quick-status__btn ops-quick-status__btn--not_attended" title="Not attended" aria-label={`Mark ${row.name} not attended`} onClick={() => setRecording({ row, status: 'not_attended' })}>
                              <Icon name="x" size={15} strokeWidth={2.4} /><span className="ops-quick-status__text">Not attended</span>
                            </button>
                          </span>
                        )}
                      </td>
                      <td data-label="Screenshot" className="ops-slot-shot-cell">
                        {row.slot_screenshot_proof
                          ? <SlotShotThumb row={row} onOpen={() => setScreenshotRow(row)} />
                          : <span className="ops-slot-shot-empty" title="No booking screenshot" aria-label="No booking screenshot">—</span>}
                      </td>
                      {/* Status (was Notes, 15 Nov mockup): the feedback badge
                          alone; the full note opens on hover, focus or tap. */}
                      <td data-label="Status" className="ops-interview-status-cell">
                        <FeedbackStatusBadge
                          feedback={feedbackMeta(row.interview_feedback)}
                          note={row.interview_attendance_remark}
                        />
                      </td>
                    </tr>
                  )
                })}
              </tbody>
          ))}
            </table>
          </div>
        </div>
      )}
      {editing && <SlotEditModal row={editing.row} busy={busyId === editing.row.id} onClose={() => setEditing(null)} onRemove={async row => { await removeSlot(row); setEditing(null) }} onSave={values => saveSlotAndNote(editing.row, values)} canCorrectRound={canEditAttendee} onResumeUploaded={() => load({ silent: true })} />}
      {recording && (
        <RecordStatusSheet
          row={recording.row}
          initialStatus={recording.status}
          busy={busyId === recording.row.id}
          canCorrectRound={canEditAttendee}
          onClose={() => setRecording(null)}
          onSave={values => saveSlotAndNote(recording.row, values)}
          onOpenFullEdit={row => { setRecording(null); openRowEdit(row) }}
        />
      )}
      {screenshotRow && <SlotScreenshotModal row={screenshotRow} onClose={() => setScreenshotRow(null)} />}
    </section>
  )
}
