import CompanyUpi from './CompanyUpi.jsx'
import { Tabs } from "../components/ui/Tabs.jsx";
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Spinner } from '../Loader.jsx'
import { SubmitSlotFileDrop } from './SubmitSlotFileDrop.jsx'
import { addDaysIso } from '../dailyOps/calendarDates.js'
import { companyName } from '../dailyOps/companyName.js'
import { formatIstCalendarDay, istDayIso } from '../utils/istTime.js'
import { matchClientFromInvite } from '../utils/inviteCandidateMatch.js'
import { bookingSourceMeta } from '../utils/bookingSource.js'
import { interviewDayIso, sortInterviewsEarliestFirst } from '../utils/interviewChronology.js'
import { Icon } from '../components/ui/Icon.jsx'
import AiNodeProgress, { analysedByLine, analysisSeconds, useAiAnalysis } from '../components/AiNodeProgress.jsx'
import './subscribedCandidatePicker.css'

export { matchClientFromInvite }

const API_BASE = typeof window !== 'undefined' && window.location.port === '3000'
  ? ''
  : (typeof window !== 'undefined' ? `${window.location.protocol}//${window.location.host}` : '')


function formatFriendlyTime(hhmm) {
  if (!hhmm) return ''
  // Already in 12h format? (e.g., "02:00 PM")
  if (/\d{1,2}:\d{2}\s*(AM|PM|am|pm)/i.test(hhmm)) return hhmm
  const [h, m] = hhmm.split(':').map(Number)
  if (Number.isNaN(h)) return hhmm
  const d = new Date()
  d.setHours(h, m || 0, 0, 0)
  return d.toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit', hour12: true })
}

/** Format ISO date (YYYY-MM-DD) to "13 Oct 2026" in IST */
function formatDisplayDate(isoDate) {
  if (!isoDate) return ''
  const [y, m, d] = isoDate.split('-').map(Number)
  if (!y || !m || !d) return ''
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString('en-IN', {
    day: 'numeric', month: 'short', year: 'numeric', timeZone: 'Asia/Kolkata'
  })
}

/**
 * What the Interview date & time field shows: "20 Oct 2026 · 02:00 PM – 02:45 PM",
 * or as much of it as is set (no end time: just the start). Empty when neither
 * a date nor a start is set. The date and each time hold together (no-break
 * spaces), so a narrow phone wraps only at "·" or "–".
 */
export function slotFieldText({ date, time, time_end } = {}) {
  if (!date && !time) return ''
  const whole = text => String(text || '').replace(/ /g, '\u00a0')
  const start = whole(normalizeTo12h(time || ''))
  const range = start ? (time_end ? `${start} – ${whole(normalizeTo12h(time_end))}` : start) : 'add\u00a0start\u00a0time'
  return `${whole(formatDisplayDate(date)) || 'add\u00a0date'} · ${range}`
}

/** Convert any time to 12-hour "hh:mm AM/PM" format */
function normalizeTo12h(val) {
  if (!val) return ''
  val = val.trim()
  // Already 12h? e.g., "02:00 PM", "2:30 pm"
  const m12 = val.match(/^(\d{1,2}):(\d{2})\s*(AM|PM|am|pm)$/i)
  if (m12) { return `${m12[1].padStart(2,'0')}:${m12[2]} ${m12[3].toUpperCase()}` }
  // Short 12h: "2 PM"
  const ms = val.match(/^(\d{1,2})\s*(AM|PM|am|pm)$/i)
  if (ms) { return `${ms[1].padStart(2,'0')}:00 ${ms[2].toUpperCase()}` }
  // 24h: "14:00"
  const m24 = val.match(/^(\d{1,2}):(\d{2})$/)
  if (m24) {
    let h = parseInt(m24[1]), min = m24[2]
    if (h === 0) return `12:${min} AM`
    if (h < 12) return `${String(h).padStart(2,'0')}:${min} AM`
    if (h === 12) return `12:${min} PM`
    return `${String(h-12).padStart(2,'0')}:${min} PM`
  }
  return val
}

/** Convert 12h "02:00 PM" to 24h "14:00" for native inputs or submission */
function to24h(val) {
  if (!val) return ''
  val = val.trim()
  // Already 24h?
  if (/^\d{1,2}:\d{2}$/.test(val)) return val
  const m = val.match(/^(\d{1,2}):(\d{2})\s*(AM|PM|am|pm)$/i)
  if (!m) return val
  let h = parseInt(m[1]), min = m[2], ap = m[3].toUpperCase()
  if (ap === 'AM' && h === 12) h = 0
  else if (ap === 'PM' && h !== 12) h += 12
  return `${String(h).padStart(2,'0')}:${min}`
}


/**
 * Whether the invite's date and start time were read with confidence: the
 * reader says no manual entry is needed, its confidence is at least 70, and it
 * did not refuse automatic booking. Only then are they filled in; anything
 * less is shown as read but left for the candidate to enter. The end time is
 * filled only alongside a confident date and start (the reader already drops
 * an end time it could not confirm). Every time here is IST: the reader
 * converts an invite written in another zone ("7am - 7:30am (UTC)" arrives as
 * 12:30 PM - 1:00 PM, with `timezone_note` saying so), and an invite whose zone
 * it cannot settle -- none written, or CST -- is not confident, so nothing is
 * filled from it (services/interview_timezones.py).
 */
export function inviteSlotConfident(ext) {
  if (!ext) return false
  if (ext.manual_fields_required) return false
  if (ext.auto_booking_safe === false) return false
  const score = Number(ext.confidence_score)
  return Number.isFinite(score) && score >= 70
}

/**
 * Correct a year the AI/OCR got wrong (2023 for 2026) without moving a real
 * past date. A date past in this year too stays past -- an interview recorded
 * late -- unless it falls in the first weeks of next year ("5 Jan" read in late
 * December). Moving every past date a year forward booked a 16 Sep 2026
 * interview, uploaded on 11 Oct, for 16 Sep 2027.
 */
const NEXT_YEAR_WINDOW_DAYS = 60
export function fixPastYear(dateStr, now = new Date()) {
  if (!dateStr) return dateStr
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(dateStr))
  if (!m) return dateStr
  const DAY = 24 * 60 * 60 * 1000
  const iso = (y, mo, d) => `${y}-${String(mo).padStart(2, '0')}-${String(d).padStart(2, '0')}`
  const dayNumber = (y, mo, d) => Date.UTC(y, mo - 1, d) / DAY
  const valid = (y, mo, d) => new Date(Date.UTC(y, mo - 1, d)).getUTCDate() === d
  const [y, mo, d] = [Number(m[1]), Number(m[2]), Number(m[3])]
  const ty = now.getFullYear()
  const today = dayNumber(ty, now.getMonth() + 1, now.getDate())
  if (today - dayNumber(y, mo, d) <= 7) return dateStr
  if (!valid(ty, mo, d) || !valid(ty + 1, mo, d)) return dateStr
  if (today - dayNumber(ty, mo, d) <= 7) return iso(ty, mo, d)
  if (dayNumber(ty + 1, mo, d) - today <= NEXT_YEAR_WINDOW_DAYS) return iso(ty + 1, mo, d)
  return iso(ty, mo, d)
}

/** De-duplicate chip values case-insensitively, removing empties */
function uniqueNonEmptyTags(values) {
  const seen = new Set()
  return values.filter(Boolean).map(v => String(v).trim()).filter(v => {
    const key = v.toLowerCase()
    if (!v || seen.has(key)) return false
    seen.add(key)
    return true
  })
}

const ROUND_OPTIONS = ['Screening', 'L1', 'L2', 'Final', 'HR']

// Verified payments that fall short of what the booking needs. Names neither
// the amount owed nor how it is set: round-wise pricing stays off this page.
const PAYMENT_SHORT_TEXT = 'The verified payment does not cover this booking yet. Attach the screenshot of the remaining payment.'

/**
 * The round option an invite clearly names ("L1 Technical", "Technical Round 1" -> L1), or '' when it names none
 * of them or more than one. Setting the reader's own words ("L1 Technical") left the select showing nothing while
 * the form believed a round was chosen, and the server then refused the booking for want of one.
 */
export function roundFromInvite(text) {
  const value = String(text || '')
  if (!value.trim()) return ''
  const found = new Set()
  const level = n => (/^(?:1|I|1st|first)$/i.test(n) ? 'L1' : 'L2')
  // "L1", "Level 2", "Level I", "Round 2", "R1", "Interview 2"
  for (const m of value.matchAll(/\b(?:L|LEVEL|ROUND|R|INTERVIEW)\s*-?\s*(1|2|II|I)\b/gi)) found.add(level(m[1]))
  // "2nd Round", "First Level", "2nd Interview Round", "Second technical round"
  for (const m of value.matchAll(/\b(1st|2nd|first|second)\s+(?:(?:technical|interview)\s+)?(?:round|level|interview)\b/gi)) found.add(level(m[1]))
  if (/\bscreening\b/i.test(value)) found.add('Screening')
  if (/\bfinal\b/i.test(value)) found.add('Final')
  if (/\bHR\b/.test(value) || /\bhuman resources\b/i.test(value)) found.add('HR')
  return found.size === 1 ? [...found][0] : ''
}

function candidateOptionKey(candidate) {
  if (!candidate) return ''
  return candidate.id ? `id-${candidate.id}` : `name-${candidate.name.toLowerCase()}`
}

export function formatCandidateDisplayName(name) {
  if (!name) return ''
  return String(name)
    .trim()
    .split(/\s+/)
    .map(w => {
      if (w.length === 1 || (w.length === 2 && w.endsWith('.'))) return w.toUpperCase()
      return w.charAt(0).toUpperCase() + w.slice(1).toLowerCase()
    })
    .join(' ')
}

const SHORT_WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']
const SHORT_MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

export function formatDayHeader(iso) {
  if (!iso) return ''
  const date = new Date(`${iso}T12:00:00Z`)
  if (Number.isNaN(date.getTime())) return iso
  const dateStr = `${SHORT_WEEKDAYS[date.getUTCDay()]}, ${date.getUTCDate()} ${SHORT_MONTHS[date.getUTCMonth()]} ${date.getUTCFullYear()}`
  const today = istDayIso()
  if (iso === today) return `Today · ${dateStr}`
  if (iso === addDaysIso(today, 1)) return `Tomorrow · ${dateStr}`
  return dateStr
}

/**
 * Day groups in the order the slots arrive. Callers sort first, earliest IST
 * start first, with the helper Daily Ops sorts with, so the days and the
 * slots inside each read top to bottom in time order.
 */
function groupSlotsByDate(slots) {
  const groups = new Map()
  for (const slot of slots) {
    const key = interviewDayIso(slot.date) || (slot.date || '').slice(0, 10)
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key).push(slot)
  }
  return [...groups.entries()].map(([date, items]) => ({ date, items }))
}

/**
 * Whether a confirmed slot's interview has ended with no outcome recorded.
 * Decided by the server with the rule Daily Ops uses (slot end in IST has
 * passed); a slot without the field is treated as upcoming.
 */
export function needsStatusUpdate(slot) {
  return slot?.slot_phase === 'needs_status_update'
}

/** Confirmed slots grouped by day. `needsUpdate` marks the ended-without-outcome section. */
function ConfirmedSlotList({ slots, needsUpdate = false }) {
  return (
    <div className="sbs-slot-list">
      {groupSlotsByDate(slots).map(({ date, items }) => (
        <div key={date} className="sbs-date-group">
          <div className="sbs-date-group__header">
            <span className="sbs-date-group__label">{formatDayHeader(date)}</span>
            <span className="sbs-date-group__count">{items.length} slot{items.length !== 1 ? 's' : ''}</span>
          </div>
          <div className="sbs-date-group__cards">
            {items.map((slot, i) => {
                  const source = bookingSourceMeta(slot.interview_booking_source)
                  // The same rule Daily Ops shows a company by: never a platform, a placeholder or the candidate.
                  const company = companyName(String(slot.company || ''), [slot.name])
                  const technology = String(slot.technology || '').trim()
                  return (
                  <div key={i} className={`sbs-confirmed-card${needsUpdate ? ' sbs-confirmed-card--awaiting' : ''}`}>
                    <div className="sbs-slot-card__icon sbs-slot-card__icon--active">
                      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75">
                        <rect x="3" y="4" width="18" height="18" rx="3"/>
                        <path d="M16 2v4M8 2v4M3 10h18" strokeLinecap="round"/>
                      </svg>
                    </div>
                    {/* Left: who and when. The booking source is a small icon
                        beside the name (its full name on hover and to a
                        reader), and an ended interview still waiting for its
                        outcome says so beside the time. */}
                    <div className="sbs-slot-card__body">
                      <div className="sbs-slot-card__name-row">
                        <div className="sbs-slot-card__name">{formatCandidateDisplayName(slot.name)}</div>
                        {source.known && (
                          <span
                            className={`sbs-source-icon sbs-source-icon--${source.tone}`}
                            title={`${source.label}: ${source.title}`}
                            role="img"
                            aria-label={source.label}
                          >
                            <Icon name={source.tone === 'auto' ? 'sparkles' : 'user-check'} size={11} strokeWidth={2.2} />
                          </span>
                        )}
                        {/* One interview booked twice, as the server's one
                            booking rule decides it (12 Oct). Different
                            interviews at one hour carry no flag. */}
                        {slot.duplicate_count > 1 && (
                          <span
                            className="sbs-duplicate-flag"
                            title={`This interview is booked ${slot.duplicate_count} times (the same invitation). Staff will keep one.`}
                          >
                            Duplicate ×{slot.duplicate_count}
                          </span>
                        )}
                      </div>
                      <div className="sbs-slot-card__line">
                        <div className="sbs-slot-card__time">
                          <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2" strokeLinecap="round"/></svg>
                          <span>{formatFriendlyTime(slot.time)}{slot.time_end ? ` – ${formatFriendlyTime(slot.time_end)}` : ''}</span>
                        </div>
                        {needsUpdate && (
                          <span className="sbs-confirmed-card__status sbs-confirmed-card__status--awaiting">
                            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2" strokeLinecap="round"/></svg>
                            Awaiting status
                          </span>
                        )}
                      </div>
                    </div>
                    {/* Right: the interview itself, most telling first --
                        company, then technology, then the round. Two
                        bookings for one candidate tell apart here. */}
                    <div className="sbs-confirmed-card__right sbs-slot-card__data">
                      {company
                        ? <span className="sbs-slot-card__company" title={company}>{company}</span>
                        : <span className="sbs-slot-card__company sbs-slot-card__company--none">Company not specified</span>}
                      <span className="sbs-slot-card__data-line">
                        {technology && <span className="sbs-slot-card__tech" title={technology}>{technology}</span>}
                        {/* An assessment has no interview round -- it is a
                            test sat alone -- so it is labelled by what it is
                            rather than by a round it never had. */}
                        {slot.booking_type === 'Assessment' ? (
                          <span
                            className="sbs-slot-card__round sbs-slot-card__round--assessment"
                            title="Online assessment, booked inside the window the invitation allowed"
                          >
                            Assessment
                          </span>
                        ) : ['Career Consultation', 'BGV Verification'].includes(slot.booking_type) ? (
                          <span
                            className="sbs-slot-card__round sbs-slot-card__round--non-interview"
                            title={`${slot.booking_type}: not an interview, so it has no round`}
                          >
                            {slot.booking_type}
                          </span>
                        ) : slot.interview_round ? (
                          <span className={`sbs-slot-card__round sbs-slot-card__round--${(slot.interview_round || '').toLowerCase().replace(/\s+/g, '')}`}>{slot.interview_round}</span>
                        ) : (
                          <span
                            className="sbs-slot-card__round sbs-slot-card__round--unspecified sbs-slot-card__round--needs-review"
                            title={slot.interview_round_evidence?.reason
                              ? `Round not specified: ${slot.interview_round_evidence.reason}`
                              : "No round is stated in this booking's evidence"}
                          >
                            Round not specified
                          </span>
                        )}
                      </span>
                    </div>
                  </div>
                  )
            })}
          </div>
        </div>
      ))}
    </div>
  )
}

/**
 * Whether the invite plainly names someone other than the chosen client: no word of one name is a word, or the
 * start of a word, of the other. "Asha" for "Asha Fakename" is the same person; an invite addressed to
 * one candidate and booked under another client is not. On 11 Oct one was, silently: a name already in the box
 * is never replaced by the invite's, and nothing said the two disagreed.
 */
export function inviteNamesAnotherClient(readName, clientName) {
  const words = value => String(value || '').toLocaleLowerCase().normalize('NFKD').replace(/[^a-z\s]/g, ' ').split(/\s+/).filter(w => w.length >= 3)
  const read = words(readName)
  const own = words(clientName)
  if (!read.length || !own.length) return false
  return !read.some(r => own.some(o => r.startsWith(o) || o.startsWith(r)))
}

function dedupeCandidates(rows) {
  const byIdentity = new Map()
  for (const row of rows || []) {
    const rawName = String(row?.name || '').trim()
    if (!rawName) continue
    const name = formatCandidateDisplayName(rawName)
    const key = candidateOptionKey({ ...row, name })
    const current = byIdentity.get(key)
    if (!current || (current.name === current.name.toUpperCase() && name !== name.toUpperCase())) {
      byIdentity.set(key, { ...row, name })
    }
  }
  return [...byIdentity.values()].sort((a, b) => a.name.localeCompare(b.name, 'en', { sensitivity: 'base' }))
}

/** Technical Designation for a round-wise booking.
 *
 * /bookings/confirm refuses a round-wise booking without one, and the invite
 * only sometimes names it, so it has to be askable. The suggestions are the
 * standard designation names (`/public/slots/designations`, the designation
 * master), but anything can be typed — a booking must never be blocked
 * because a role is missing from a list.
 */
function SlotTechnologyPicker({ options, value, onChange, disabled }) {
  const [open, setOpen] = useState(false)
  const rootRef = useRef(null)
  const query = value.trim().toLocaleLowerCase()
  const matches = useMemo(
    () => options.filter(t => t.toLocaleLowerCase().includes(query)),
    [options, query],
  )
  useEffect(() => {
    function close(e) { if (!rootRef.current?.contains(e.target)) setOpen(false) }
    document.addEventListener('pointerdown', close)
    return () => document.removeEventListener('pointerdown', close)
  }, [])
  return (
    <div ref={rootRef} className="sbs-picker">
      <div className="sbs-picker__input-wrap">
        <svg className="sbs-picker__icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
          <path d="M8 18 3 12l5-6M16 6l5 6-5 6" strokeLinecap="round" strokeLinejoin="round"/>
        </svg>
        <input className="sbs-input sbs-name-input" value={value}
          onChange={e => { onChange(e.target.value); setOpen(true) }}
          onFocus={() => setOpen(true)}
          placeholder="Choose or type the designation" disabled={disabled}
          aria-autocomplete="list" aria-expanded={open} aria-controls="sbs-technology-options" />
        <button type="button" className="sbs-picker__toggle" onClick={() => setOpen(v => !v)} disabled={disabled} aria-label="Show designations" aria-expanded={open}>
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5"><path d="M6 9l6 6 6-6"/></svg>
        </button>
      </div>
      {open && (
        <div id="sbs-technology-options" className="sbs-picker__menu" role="listbox">
          {matches.length ? matches.map(t => (
            <button key={t} type="button" role="option"
              aria-selected={t.toLocaleLowerCase() === query} tabIndex={(t.toLocaleLowerCase() === query) ? 0 : -1}
              className="sbs-picker__option"
              onClick={() => { onChange(t); setOpen(false) }}>{t}</button>
          )) : <p className="sbs-picker__empty">No matches</p>}
        </div>
      )}
    </div>
  )
}

/** Why a Profile Service list is empty, said where the list would be. */
export const NO_SUBSCRIBED_CANDIDATES =
  'No subscribed Profile Service candidates yet.'

/**
 * Profile Service books a subscribed candidate who is already on Candidates --
 * never a typed name, which made a new client or booked someone no longer
 * subscribed. The list is the server's (`/public/slots/candidates`: profile
 * service, In progress, not barred), the same one `/bookings/confirm` holds a
 * booking to, so what can be chosen here is exactly what can be booked.
 *
 * The box searches; only choosing from the list sets the candidate. Closed, it
 * shows who is chosen. The list is read again each time it opens, so a
 * candidate subscribed since the page loaded is there without a reload.
 */
function SubscribedCandidatePicker({ candidates, selected, value, onChoose, onOpen, disabled, loading }) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)
  const rootRef = useRef(null)
  const inputRef = useRef(null)
  const menuRef = useRef(null)
  const options = useMemo(() => dedupeCandidates(candidates), [candidates])
  const needle = query.trim().toLocaleLowerCase()
  const matches = useMemo(
    () => (needle ? options.filter(c => c.name.toLocaleLowerCase().includes(needle)) : options),
    [options, needle],
  )
  useEffect(() => {
    function close(e) { if (!rootRef.current?.contains(e.target)) { setOpen(false); setQuery('') } }
    document.addEventListener('pointerdown', close)
    return () => document.removeEventListener('pointerdown', close)
  }, [])
  // Reopened with nothing typed, the list starts at the chosen candidate,
  // highlighted and in view (24 Nov); a search starts at its first match.
  const selectedKey = candidateOptionKey(selected)
  const chosenIndex = matches.findIndex(c => candidateOptionKey(c) === selectedKey)
  useEffect(() => { setActive(!needle && chosenIndex >= 0 ? chosenIndex : 0) }, [needle, open])
  useEffect(() => {
    if (!open) return
    const chosen = menuRef.current?.querySelector('[aria-selected="true"]')
    if (chosen && typeof chosen.scrollIntoView === 'function') chosen.scrollIntoView({ block: 'nearest' })
  }, [open])
  // When a candidate was last chosen: a tap that lands on the box within a
  // moment of choosing is the same tap, not a request to open the list again.
  const chosenAt = useRef(0)
  const show = () => {
    if (Date.now() - chosenAt.current < 400) return
    if (!open) { setOpen(true); setQuery(''); onOpen?.() }
  }
  // Choosing closes the list and shows the name in the box. The box also lets
  // go of focus, so a phone's keyboard closes and the next tap on the box
  // opens the list again rather than finding it already focused.
  const choose = c => { chosenAt.current = Date.now(); onChoose(c); setOpen(false); setQuery(''); inputRef.current?.blur() }
  // The picker sits inside the field's <label>. Safari (every iPhone browser)
  // passes a tap on an option's text -- a span inside the option button -- on
  // to the label's input as a click, which reopened the list the tap had just
  // closed. Cancelling the click's default stops that hand-off for every press
  // inside the picker except on the search box itself (24 Nov).
  const stopLabelHandOff = e => { if (e.target !== inputRef.current) e.preventDefault() }
  // A tap on the list must not blur the box first: on a phone that closed the
  // keyboard and moved the list under the finger before the tap landed.
  const keepFocus = e => e.preventDefault()
  const onKeyDown = e => {
    if (e.key === 'ArrowDown') { e.preventDefault(); show(); setActive(i => Math.min(matches.length - 1, i + 1)) }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setActive(i => Math.max(0, i - 1)) }
    else if (e.key === 'Enter' && open) { e.preventDefault(); if (matches[active]) choose(matches[active]) }
    else if (e.key === 'Escape') { setOpen(false); setQuery('') }
  }
  const empty = !loading && !options.length
  return (
    <div ref={rootRef} className="sbs-picker sbs-profile-picker" onClick={stopLabelHandOff}>
      <div className="sbs-picker__input-wrap">
        <svg className="sbs-picker__icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
          <circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>
        </svg>
        <input ref={inputRef} className="sbs-input sbs-name-input" value={open ? query : value}
          onChange={e => {
            const typed = e.target.value
            setQuery(typed); setOpen(true)
            // A listed candidate's whole name, typed out, is choosing them;
            // anything else only searches.
            const exact = options.filter(c => c.name.toLocaleLowerCase() === typed.trim().toLocaleLowerCase())
            if (exact.length === 1 && candidateOptionKey(exact[0]) !== selectedKey) onChoose(exact[0])
          }}
          onFocus={show} onClick={show} onKeyDown={onKeyDown}
          placeholder={loading ? 'Loading…' : empty ? 'None subscribed yet' : open && value ? value : 'Search candidates'}
          disabled={disabled} autoComplete="off"
          aria-label="Profile Service candidate" aria-autocomplete="list" aria-expanded={open}
          aria-controls="sbs-candidate-options"
          aria-activedescendant={open && matches[active] ? `sbs-candidate-${encodeURIComponent(candidateOptionKey(matches[active]))}` : undefined} />
        <button type="button" className="sbs-picker__toggle" onMouseDown={keepFocus} onClick={() => (open ? (setOpen(false), setQuery('')) : show())} disabled={disabled} aria-label="Show subscribed candidates" aria-expanded={open}>
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5"><path d="M6 9l6 6 6-6"/></svg>
        </button>
      </div>
      {open && (
        <div ref={menuRef} id="sbs-candidate-options" className="sbs-picker__menu" role="listbox" aria-label="Subscribed Profile Service candidates" onMouseDown={keepFocus}>
          {matches.map((c, index) => (
            <button key={encodeURIComponent(candidateOptionKey(c))} id={`sbs-candidate-${encodeURIComponent(candidateOptionKey(c))}`} type="button" role="option"
              aria-selected={candidateOptionKey(c) === selectedKey} tabIndex={(candidateOptionKey(c) === selectedKey) ? 0 : -1}
              className={`sbs-picker__option sbs-profile-option${index === active ? ' is-active' : ''}${candidateOptionKey(c) === selectedKey ? ' is-selected' : ''}`}
              onMouseEnter={() => setActive(index)}
              onClick={() => choose(c)}>
              <span className="sbs-profile-option__name">{c.name}</span>
              {/* Seen, not part of the option's name: the chosen profile shows it. */}
              {c.technology && <span className="sbs-profile-option__tech" aria-hidden="true">{c.technology}</span>}
            </button>
          ))}
          {!matches.length && (
            <p className="sbs-picker__empty" role="status">
              {loading ? 'Loading candidates…' : empty ? NO_SUBSCRIBED_CANDIDATES : `No subscribed candidate matches “${query.trim()}”.`}
            </p>
          )}
        </div>
      )}
    </div>
  )
}

/**
 * The chosen candidate's profile, as Candidates holds it.
 *
 * The payment line reads the same payment state as the payment card: the
 * profile's own payment answer when the list says payment details come per
 * selection (the list has carried no balance since 7 Dec). Reading the list
 * entry there made every profile show "Paid up" above a card asking for the
 * amount due. With no answer yet, or none this visitor may see, the line is
 * left out rather than guessed.
 */
function ProfileCandidateDetails({ candidate, payment }) {
  if (!candidate) return null
  const known = payment && typeof payment.balance_due === 'number'
  const due = known ? Number(payment.balance_due) || 0 : 0
  return (
    <dl className="sbs-profile-details" aria-label={`${candidate.name}'s profile`}>
      <div><dt>Technology</dt><dd>{candidate.technology || 'Not recorded'}</dd></div>
      {known && <div><dt>Payment</dt><dd className={due > 0 ? 'is-due' : 'is-clear'}>{due > 0 ? `₹${due.toLocaleString('en-IN')} due` : 'Paid up'}</dd></div>}
      {/* No payment message here: the payment card below says the same,
          with the amount due (owner, 24 Nov). */}
    </dl>
  )
}

function formatFriendlyShortDate(iso) {
  return formatIstCalendarDay(iso, { year: undefined }) || iso || ''
}

/** Compact payment result row — single line: ✓ ₹2,000 | UTR xxxx | PhonePe | 18 Aug */
function PaymentAiResultCard({ ai }) {
  if (!ai) return null
  const verified = ai.verified
  const amount = ai.amount ? `₹${Number(ai.amount).toLocaleString('en-IN')}` : null
  const utr = ai.utr_number || ai.reference_number || (ai.transaction_id ? String(ai.transaction_id).slice(-8) : null)
  const app = ai.payment_app || 'PhonePe'
  const date = ai.payment_date ? formatFriendlyShortDate(ai.payment_date) : ''
  const status = ai.status || 'unknown'
  const isOk = verified || status === 'success'

  const parts = [
    amount,
    utr ? `UTR ${utr}` : null,
    app,
    date
  ].filter(Boolean)

  return (
    <div className={`sbs-pay-item ${isOk ? 'sbs-pay-item--ok' : 'sbs-pay-item--warn'}`}>
      <span className="sbs-pay-item__icon">{isOk ? '✓' : '⚠'}</span>
      <span className="sbs-pay-item__text">{parts.join(' | ')}</span>
    </div>
  )
}

/** Bring a field into view and put the cursor in it.
 *
 * `block: 'center'` rather than the default: on a phone the sticky Confirm bar
 * covers the bottom of the form, and scrolling a field just into view can leave
 * it underneath. `preventScroll` on the focus stops the browser undoing the
 * smooth scroll with a jump of its own.
 */
/** Read an API response without assuming it is JSON.
 *
 * A 502 from the proxy arrives as HTML and a 413 arrives with no body at all;
 * `res.json()` throws on both, and the caller's catch then reported those as a
 * network fault. This carries the status into the message instead of inventing
 * a cause for it.
 */
async function readApiResponse(response) {
  // Try to parse first and ask what it was afterwards. Keying off the declared
  // content-type instead turned every response without that header into an
  // empty object -- the body was there and readable, and the caller got {}.
  //
  // A body can only be read once, so keep a clone for the failure path where
  // one is available; stubs and older environments simply lose the excerpt.
  const spare = typeof response.clone === 'function' ? response.clone() : null
  try {
    return await response.json()
  } catch {
    // Not JSON: a proxy error page, most often.
  }
  let text = ''
  try {
    text = await (spare || response).text()
  } catch {
    text = ''
  }
  if (response.ok) return {}
  const detail = text.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 120)
  throw new Error(`The server returned ${response.status}.${detail ? ` ${detail}` : ''}`)
}

function focusField(ref) {
  const node = ref?.current
  if (!node) return
  // Both calls are optional. jsdom implements neither, and a container element
  // is not focusable at all -- neither is a reason for a submit to blow up, so
  // the field simply does not move rather than the click failing.
  if (typeof node.scrollIntoView === 'function') {
    try {
      node.scrollIntoView({ behavior: 'smooth', block: 'center' })
    } catch {
      /* older engines reject the options object; position is cosmetic */
    }
  }
  if (typeof node.focus === 'function') {
    try {
      node.focus({ preventScroll: true })
    } catch {
      /* preventScroll is not universal, and focus is a convenience here */
    }
  }
}

const CALENDAR_ICON = (
  <svg className="sbs-lead-icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
    <rect x="3" y="4.5" width="18" height="16.5" rx="2.5" /><path d="M16 2.5v4M8 2.5v4M3 10h18" strokeLinecap="round" />
  </svg>
)
// The mockup's leading icons (19 Oct): service type, company, round.
const LAYERS_ICON = (
  <svg className="sbs-lead-icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" aria-hidden="true">
    <path d="M12 3 3 7.5 12 12l9-4.5L12 3Z" /><path d="m3 12 9 4.5 9-4.5" /><path d="m3 16.5 9 4.5 9-4.5" />
  </svg>
)
const BUILDING_ICON = (
  <svg className="sbs-lead-icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
    <rect x="5" y="3" width="14" height="18" rx="1.5" /><path d="M9 7h2M13 7h2M9 11h2M13 11h2M9 15h2M13 15h2M10.5 21v-3h3v3" strokeLinecap="round" />
  </svg>
)
const LIST_ICON = (
  <svg className="sbs-lead-icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">
    <path d="M9 6h11M9 12h11M9 18h11" /><circle cx="4.5" cy="6" r="0.9" fill="currentColor" /><circle cx="4.5" cy="12" r="0.9" fill="currentColor" /><circle cx="4.5" cy="18" r="0.9" fill="currentColor" />
  </svg>
)
const CHEVRON = (
  <svg className="sbs-select__arrow" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><path d="M6 9l6 6 6-6" /></svg>
)

/**
 * Interview date & time (IST): one field for the date, the start and the end
 * (19 Oct mockup). It shows what is set; tapping it opens one picker -- the
 * phone's own date and time pickers -- for all three. The values are the
 * page's: filled from the invite when it was read confidently, corrected here,
 * and booked exactly as shown. It opens once the invite is read, so a later
 * upload can never wipe what was set by hand.
 */
function SlotWhenField({ date, time, timeEnd, onDate, onTime, onTimeEnd, disabled, waiting, buttonRef, missing, children }) {
  const [open, setOpen] = useState(false)
  const rootRef = useRef(null)
  useEffect(() => {
    if (!open) return undefined
    const close = e => { if (!rootRef.current?.contains(e.target)) setOpen(false) }
    const escape = e => { if (e.key === 'Escape') setOpen(false) }
    document.addEventListener('pointerdown', close)
    document.addEventListener('keydown', escape)
    return () => { document.removeEventListener('pointerdown', close); document.removeEventListener('keydown', escape) }
  }, [open])
  useEffect(() => { if (disabled) setOpen(false) }, [disabled])
  const text = slotFieldText({ date, time, time_end: timeEnd })
  return (
    <div ref={rootRef} className="sbs-field sbs-when">
      <span className="sbs-label" id="sbs-when-label">Interview date &amp; time (IST) <span className="sbs-required" aria-hidden="true">*</span></span>
      <button
        ref={buttonRef}
        type="button"
        className={`sbs-select sbs-select--custom sbs-when__button${text ? '' : ' sbs-when__button--empty'}${missing ? ' sbs-when__button--missing' : ''}`}
        aria-labelledby="sbs-when-label sbs-when-value"
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={() => setOpen(v => !v)}
        disabled={disabled}
      >
        <span className="sbs-lead">
          {CALENDAR_ICON}
          <span id="sbs-when-value" className="sbs-when__value">{text || (waiting ? 'Read from the invite' : 'Select date & time')}</span>
        </span>
        {CHEVRON}
      </button>
      {open && (
        <div className="sbs-when__panel" role="dialog" aria-label="Interview date and time (IST)">
          <label className="sbs-field">
            <span className="sbs-label">Interview date</span>
            <input className="sbs-input" type="date" value={date} onChange={e => onDate(e.target.value)} />
          </label>
          <div className="sbs-field-row">
            <label className="sbs-field">
              <span className="sbs-label">Start time (IST)</span>
              <input className="sbs-input" type="time" value={to24h(normalizeTo12h(time))} onChange={e => onTime(normalizeTo12h(e.target.value))} />
            </label>
            <label className="sbs-field">
              <span className="sbs-label">End time (IST)</span>
              <input className="sbs-input" type="time" value={to24h(normalizeTo12h(timeEnd))} onChange={e => onTimeEnd(normalizeTo12h(e.target.value))} />
            </label>
          </div>
          <button type="button" className="sbs-when__done" onClick={() => setOpen(false)}>Done</button>
        </div>
      )}
      {children}
    </div>
  )
}

export function SubmitSlotPage() {
  const [tab, setTab] = useState('book')
  const [candidates, setCandidates] = useState([])
  const [booked, setBooked] = useState([])
  // Signed out, the server leaves out the client and technology (names are
  // shown in full to everyone since 12 Oct).
  const [, setBookedDetailsWithheld] = useState(false)
  // Earliest first on this page whatever order the payload holds: the one
  // rule Daily Ops uses, from each slot's IST start.
  const awaitingSlots = useMemo(() => sortInterviewsEarliestFirst(booked.filter(needsStatusUpdate)), [booked])
  const upcomingSlots = useMemo(() => sortInterviewsEarliestFirst(booked.filter(slot => !needsStatusUpdate(slot))), [booked])
  const [loading, setLoading] = useState(true)
  const [readErrors, setReadErrors] = useState({})
  const [hasBookedSnapshot, setHasBookedSnapshot] = useState(false)
  const [perSelectionPayment, setPerSelectionPayment] = useState(false)
  const [profilePayment, setProfilePayment] = useState(null)
  const [profilePaymentRetry, retryProfilePayment] = useState(0)
  // A signed-out visitor proves the profile is theirs with a phone number on
  // it before its payment status is shown (11 Dec 2026). Sent as
  // verify_phone, never as the booking's phone.
  const [profilePhone, setProfilePhone] = useState('')
  const [profilePhoneAsked, setProfilePhoneAsked] = useState('')
  const [busy, setBusy] = useState(false)
  const [parsing, setParsing] = useState(false)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')
  const [name, setName] = useState('')
  const [profileKey, setProfileKey] = useState('')
  const [roundWisePhone, setRoundWisePhone] = useState('')
  const [parsedSlot, setParsedSlot] = useState(null)
  const [slotFile, setSlotFile] = useState(null)
  const [slotPreview, setSlotPreview] = useState('')
  // A fee paid in instalments produces one proof per transfer, so the booking
  // carries a list of proof ids rather than a single one.
  const [paymentProofIds, setPaymentProofIds] = useState([])
  const [paymentTotals, setPaymentTotals] = useState(null)
  const [paymentRequirement, setPaymentRequirement] = useState(null)
  const [sessionFile, setSessionFile] = useState(null)
  const [sessionPreview, setSessionPreview] = useState('')
  const [manualDate, setManualDate] = useState('')
  const [manualTime, setManualTime] = useState('')
  // End time (IST) -- optional, and booked only as filled in here.
  const [manualEnd, setManualEnd] = useState('')
  // True once a person has said an invite time written with no zone is IST.
  // Sent with the booking, so the record says who decided the zone.
  const [timezoneConfirmedIst, setTimezoneConfirmedIst] = useState(false)
  // What the invite reader returned, shown back before confirmation: each
  // field's read value and whether the date and times were read confidently.
  const [interviewRound, setInterviewRound] = useState('')
  const roundChosenManually = useRef(false)
  const [technology, setTechnology] = useState('')
  // The company the interview is with. Required: it is read from the invite
  // when the invite names it, and typed when it does not. Saved with the
  // booking, so Confirmed slots and Daily Ops show it.
  const [company, setCompany] = useState('')
  // Whether what is in the box came from the invite rather than from the
  // candidate, so the hint can say which, and so another invite may replace it.
  // True once the candidate has typed one. What they typed is never replaced by
  // a reading; a ref, because a reading arrives after the render that started it.
  const companyTypedRef = useRef(false)
  // Keep the extracted name even when a candidate was selected by hand so
  // the existing invite mismatch confirmation still applies.
  const [inviteReadName, setInviteReadName] = useState('')
  const [inviteNameChecked, setInviteNameChecked] = useState(false)
  const [serviceType, setServiceType] = useState('profile_service')
  const [showServiceDrop, setShowServiceDrop] = useState(false)
  // Which one field the form is currently asking for, not merely that a
  // submit was attempted. The boolean lit every hint at once, so an empty form
  // answered a single click with six warnings and a global alert on top --
  // "show only the first error" and "no duplicate global + field error" are the
  // same fix: name the field, and say it in one place.
  const [missingField, setMissingField] = useState('')
  const [aiExtraction, setAiExtraction] = useState(null)
  const [aiBlocked, setAiBlocked] = useState('')
  // One ref per field the validation sequence can stop at, so the first
  // problem can be brought into view instead of being highlighted somewhere
  // off screen.
  const nameRef = useRef(null)
  // Client name renders as a text input for round-wise and a picker for
  // profile service, so the wrapper is what the sequence scrolls to; nameRef
  // is only for putting the cursor in the box when that box exists.
  const nameFieldRef = useRef(null)
  const phoneRef = useRef(null)
  const profilePhoneRef = useRef(null)
  const technologyRef = useRef(null)
  const companyRef = useRef(null)
  const roundRef = useRef(null)
  const whenRef = useRef(null)
  const paymentRef = useRef(null)
  const inviteRef = useRef(null)
  const [userEditedFields, setUserEditedFields] = useState({})
  const [paymentAiResults, setPaymentAiResults] = useState([])
  const [paymentRejected, setPaymentRejected] = useState([])
  const [paymentAnalysing, setPaymentAnalysing] = useState(false)
  // The server's report of which AI node is reading each upload -- live while
  // it runs, final once its response arrives -- and how long it took. Its
  // outcome also says whether the last payment upload was accepted, so the
  // time is shown beside the result it produced rather than an earlier one.
  const { analysis: paymentAnalysis, begin: beginPaymentAnalysis, reset: resetPaymentAnalysis } = useAiAnalysis(API_BASE)
  const { analysis: inviteAnalysis, begin: beginInviteAnalysis, reset: resetInviteAnalysis } = useAiAnalysis(API_BASE)
  // Instalments can be uploaded one at a time and read by different nodes, so
  // the payment result names every node that verified any of them.
  const [paymentAnalysedBy, setPaymentAnalysedBy] = useState([])

  const effectiveName = name.trim()
  const profileService = serviceType === 'profile_service'
  const inviteMatch = useMemo(() => profileService
    ? matchClientFromInvite(inviteReadName, candidates)
    : null, [profileService, inviteReadName, candidates])
  const selected = profileKey
    ? candidates.find(candidate => candidateOptionKey(candidate) === profileKey)
    : null
  // A name Daily Ops can show: never a job type, a platform or the candidate's own.
  const companyOk = !!companyName(company, [name, selected?.name])
  const inviteMismatch = (selected && inviteMatch?.candidate
    && candidateOptionKey(inviteMatch.candidate) !== profileKey)
    || inviteNamesAnotherClient(inviteReadName, name)

  useEffect(() => {
    // The candidate list may finish loading after the image analysis.
    if (name || loading || readErrors.book || !inviteMatch?.candidate) return
    setName(inviteMatch.candidate.name)
    setProfileKey(candidateOptionKey(inviteMatch.candidate))
  }, [name, loading, readErrors.book, inviteMatch])

  // Suggestions only — the standard designation names from the designation
  // master, the same names every page offers. Anything else can still be typed.
  const [technologyOptions, setTechnologyOptions] = useState([])
  useEffect(() => {
    let live = true
    fetch(`${API_BASE}/public/slots/designations`)
      .then(response => (response.ok ? response.json() : null))
      .then(data => { if (live && Array.isArray(data?.designations)) setTechnologyOptions(data.designations) })
      .catch(() => {})
    return () => { live = false }
  }, [])

  const effectiveTechnology = (technology || parsedSlot?.technology || '').trim()

  const bookingSlot = useMemo(() => {
    // The date and times booked are exactly what the fields hold: a confident
    // reading fills them, a doubtful one does not, and the candidate can always
    // correct them. Nothing falls back to an unconfirmed reading.
    const effectiveDate = manualDate
    const effectiveTime = normalizeTo12h(manualTime)
    const effectiveEnd = normalizeTo12h(manualEnd)
    if (effectiveDate && effectiveTime) return { ...parsedSlot, date: effectiveDate, time: to24h(effectiveTime), time_end: to24h(effectiveEnd), interview_round: interviewRound }
    return null
  }, [parsedSlot, manualDate, manualTime, manualEnd, interviewRound])

  const effectiveBookingDate = manualDate
  const isPastDate = (() => {
    if (!effectiveBookingDate) return false
    const today = new Date(); today.setHours(0,0,0,0)
    const d = new Date(effectiveBookingDate + 'T00:00:00'); d.setHours(0,0,0,0)
    return d < today
  })()

  // Once the invite has been read, its date and times are always shown as
  // fields, filled when read confidently and empty otherwise, so they can be
  // checked and corrected before Confirm.
  const showSlotFields = Boolean(slotFile && !parsing && !aiBlocked)
  // Read confidently: the date and times were filled from the invite. The
  // fallback reader (no AI result) is never confident.
  const inviteConfident = Boolean(aiExtraction) && inviteSlotConfident(aiExtraction)
  // The invite was in another zone and the fields hold its IST time: say what
  // the invite itself showed ("7:00 AM – 7:30 AM UTC, which is 12:30 PM – ...").
  const timezoneNote = aiExtraction?.timezone_status === 'converted' ? (aiExtraction.timezone_note || '') : ''
  // The invite's time was read clearly but no zone is written. It is not
  // assumed to be IST; a person who knows it is can say so in one tap.
  const inviteSourceRange = aiExtraction?.source_start_time
    ? [aiExtraction.source_start_time, aiExtraction.source_end_time].filter(Boolean).join(' – ')
    : ''
  const timezoneConfirmable = Boolean(
    aiExtraction?.timezone_confirmable && aiExtraction?.source_interview_date && inviteSourceRange,
  ) && !timezoneConfirmedIst
  function confirmInviteTimeIsIst() {
    setManualDate(fixPastYear(aiExtraction.source_interview_date))
    setManualTime(normalizeTo12h(aiExtraction.source_start_time))
    setManualEnd(normalizeTo12h(aiExtraction.source_end_time || ''))
    setTimezoneConfirmedIst(true)
  }
  const endBeforeStart = (() => {
    const start = to24h(normalizeTo12h(manualTime))
    const end = to24h(normalizeTo12h(manualEnd))
    return /^\d{2}:\d{2}$/.test(start) && /^\d{2}:\d{2}$/.test(end) && end <= start
  })()
  // Uploading a proof is no longer the same as having paid: instalments only
  // clear the fee once they add up, and the server decides when they do.
  const paymentComplete = Boolean(paymentProofIds.length && paymentTotals?.payment_complete)
  // Round-wise candidates are typed in and need not exist on the profile
  // roster, so there is no roster row to read a balance from. Reading one
  // anyway is what hid the payment card for every new round-wise candidate.
  // The backend rule answers instead — and a lookup that fails must not hide
  // the payment step, because round-wise always owes the round tariff unless a
  // Re-Service grant waives it.
  const roundWise = serviceType === 'round_wise'
  const profileId = roundWise || !perSelectionPayment ? '' : selected?.id || ''
  const profileName = profileId ? selected.name : ''
  const selectedPayment = profileId
    ? (profilePayment?.id === profileId ? profilePayment : null)
    : selected
  const profilePaymentPending = Boolean(profileId && !selectedPayment?.data)
  const paymentState = profileId ? selectedPayment?.data : selectedPayment

  // Typing a number asks again only once it is a whole number, and only after
  // a pause: every wrong one counts toward the server's limit.
  useEffect(() => {
    const digits = profilePhone.replace(/\D/g, '')
    if (digits.length < 10) { setProfilePhoneAsked(''); return undefined }
    const timer = setTimeout(() => setProfilePhoneAsked(profilePhone.trim()), 500)
    return () => clearTimeout(timer)
  }, [profilePhone])

  useEffect(() => {
    if (!profileId) { setProfilePayment(null); return undefined }
    setProfilePayment(current => (current?.id === profileId && current?.verify ? { ...current, checking: true } : null))
    const controller = new AbortController()
    const params = new URLSearchParams({ candidate_id: profileId, name: profileName })
    if (profilePhoneAsked) params.set('verify_phone', profilePhoneAsked)
    async function readPayment() {
      try {
        const response = await fetch(`${API_BASE}/public/slots/profile-payment?${params}`, {
          cache: 'no-store', signal: controller.signal,
        })
        const data = await response.json()
        if (response.status === 429) {
          if (!controller.signal.aborted) setProfilePayment({ id: profileId, verify: true, message: data.message || 'Too many attempts. Try again later.' })
          return
        }
        if (response.ok && data.status === 'ok' && data.verification_required) {
          if (!controller.signal.aborted) setProfilePayment({ id: profileId, verify: true, failed: Boolean(data.verification_failed) })
          return
        }
        if (!response.ok || data.status !== 'ok' || typeof data.needs_payment_proof !== 'boolean') {
          throw new Error('Could not check the booking payment status.')
        }
        if (!controller.signal.aborted) setProfilePayment({ id: profileId, data })
      } catch {
        if (!controller.signal.aborted) setProfilePayment({ id: profileId, error: true })
      }
    }
    readPayment()
    return () => controller.abort()
  }, [profileId, profileName, profilePaymentRetry, profilePhoneAsked])
  const profilePhoneNeeded = Boolean(profileId && selectedPayment?.verify)
  const profilePhoneVerified = Boolean(profileId && selectedPayment?.data?.verified)
  // Once asked for, the field stays while the visitor has a number in it: it
  // does not vanish on a match, or blink out while a correction is re-checked.
  const profilePhoneShown = profilePhoneNeeded || profilePhoneVerified || Boolean(profileId && profilePhone)

  const paymentRequired = roundWise
    ? (paymentRequirement?.payment_required ?? true)
    : Boolean(paymentState?.needs_payment_proof)
  const profileBalance = roundWise ? 0 : Number(paymentState?.balance_due) || 0
  const profileLocked = !roundWise && Boolean(paymentState?.payment_blocked ?? paymentState?.needs_payment_proof)
  const profileReminder = !roundWise && !profileLocked && profileBalance > 0
  // No phone on file to check against: the page is told whether a payment
  // holds the booking, never how much (11 Dec 2026).
  const balanceWithheld = !roundWise && Boolean(paymentState?.balance_withheld)
  const pendingText = balanceWithheld ? 'A payment is pending on this profile.' : `\u20b9${profileBalance.toLocaleString('en-IN')} payment pending.`
  const lockedText = `${pendingText} Clear the balance to book another interview slot.`
  // Never computed here — every figure comes from the backend.
  const paymentAmountDue = roundWise
    ? (paymentRequirement?.amount_due ?? paymentTotals?.amount_due ?? null)
    : balanceWithheld ? null : profileBalance
  // Round-wise shows no price, minimum or pricing explanation: the amount is
  // agreed off this page. The backend still enforces its own floor through
  // payment_complete and /bookings/confirm; the page simply never repeats it.
  const needsPaymentProof = Boolean(paymentRequired && !paymentComplete)
  // Verified screenshots that do not yet add up to what this booking needs.
  // Those receipts are done: what is missing is the rest of the payment, never
  // the screenshot. Telling a candidate whose receipt was verified to "Attach
  // the payment screenshot" sent them to upload the same receipt again, which
  // the duplicate check then refused.
  const paymentShort = Boolean(paymentProofIds.length && !paymentComplete)
  // A proof is filed under the candidate it belongs to -- round-wise by phone --
  // and changing the name or phone afterwards discards it. Screenshots are
  // therefore taken only once those are known, which is also the moment their
  // analysis can start straight away: there is nothing to hold and nothing to
  // save later.
  const paymentUploadReady = Boolean(effectiveName && (!roundWise || roundWisePhone.trim()))
  // Confirm stays enabled; submitBook checks the invite, the date and time and
  // the payment on click, as it checks every other required field.

  // Asked of the backend, never derived here. The Re-Service waiver depends on
  // who is booking and for which round, so it is re-asked as those change.
  useEffect(() => {
    if (!roundWise) { setPaymentRequirement(null); return undefined }
    // Identity changes invalidate an earlier answer immediately. In
    // particular, a previous candidate's Re-Service waiver must never remain
    // visible while the new requirement is being fetched.
    setPaymentRequirement(null)
    let cancelled = false
    const timer = setTimeout(async () => {
      try {
        const params = new URLSearchParams({
          service_type: 'round_wise',
          name: effectiveName,
          phone: roundWisePhone.trim(),
          candidate_id: selected?.id || '',
          interview_round: interviewRound,
        })
        let res = await fetch(`${API_BASE}/public/slots/payment-requirement?${params}`, { cache: 'no-store' })
        // Supports a rolling release where the new frontend arrives before the
        // canonical endpoint. The compatibility route delegates to the same
        // backend authority once both versions are present.
        if (!res.ok) {
          res = await fetch(`${API_BASE}/public/slots/payment-info?${params}`, { cache: 'no-store' })
        }
        const data = await res.json()
        if (!cancelled && data.status === 'ok') {
          setPaymentRequirement({
            ...data,
            payment_required: data.payment_required ?? data.needs_payment,
            re_service: data.re_service ?? data.waived,
          })
        }
      } catch { /* keep whatever is known; the step stays reachable either way */ }
    }, 250)
    return () => { cancelled = true; clearTimeout(timer) }
  }, [roundWise, effectiveName, roundWisePhone, interviewRound, selected?.id])

  const resetPaymentProofs = useCallback(() => {
    setPaymentProofIds([])
    setPaymentTotals(null)
    setPaymentAiResults([])
    setPaymentRejected([])
    resetPaymentAnalysis()
    setPaymentAnalysedBy([])
  }, [resetPaymentAnalysis])

  // Everything the Book slot form holds, cleared once a booking is confirmed so
  // the next one starts from nothing: every field, both uploads and their
  // previews, both analyses -- results, the node that read them and the time
  // they took -- and every warning. The confirmed booking is saved on the
  // server and listed under Confirmed slots; that list, the roster and the open
  // tab are left alone. Previews are released by the effect that owns them.
  // What an invite says the company is. A reading replaces an earlier reading, and
  // an invite that names none (or is refused, or is removed) clears it, so the
  // previous invite's company is never left standing for this one. What the
  // candidate typed is theirs: it is kept.
  const applyInviteCompany = useCallback(name => {
    if (companyTypedRef.current) return
    const read = String(name || '').trim()
    setCompany(read)
  }, [])

  const typeClientName = value => {
    setInviteNameChecked(false)
    setProfileKey('')
    setName(value)
    resetPaymentProofs()
  }

  const chooseProfile = candidate => {
    typeClientName(candidate.name)
    setProfileKey(candidateOptionKey(candidate))
    setProfilePhone('')
  }

  // Changing the service type clears the name, technology and any payment,
  // exactly as before; the technology the invite named is put back, because the
  // invite is read before the service type is chosen.
  const chooseServiceType = type => {
    setShowServiceDrop(false)
    if (type === serviceType) return
    setServiceType(type); setName(''); setProfileKey(''); setProfilePhone('')
    setTechnology(parsedSlot?.technology || "")
    setUserEditedFields(prev => ({ ...prev, technology: false }))
    resetPaymentProofs()
  }

  const resetBookForm = useCallback(() => {
    setName(''); setProfileKey(''); setRoundWisePhone(''); setProfilePhone(''); setServiceType('profile_service'); setShowServiceDrop(false)
    setSlotFile(null); setSlotPreview(''); setParsedSlot(null)
    setManualDate(''); setManualTime(''); setManualEnd(''); setTimezoneConfirmedIst(false)
    setInterviewRound(''); setTechnology(''); setCompany('')
    companyTypedRef.current = false
    roundChosenManually.current = false
    setInviteReadName(''); setInviteNameChecked(false)
    setSessionFile(null); setSessionPreview('')
    setAiExtraction(null); setAiBlocked(''); setUserEditedFields({})
    resetInviteAnalysis()
    resetPaymentProofs(); setPaymentRequirement(null)
    setMissingField(''); setError('')
  }, [resetPaymentProofs, resetInviteAnalysis])

  const candidatesReadAt = useRef(0)
  const refreshCandidates = useCallback(async ({ force = false } = {}) => {
    if (!force && Date.now() - candidatesReadAt.current < 20000) return
    candidatesReadAt.current = Date.now()
    try {
      const response = await fetch(`${API_BASE}/public/slots/candidates`, { cache: 'no-store' })
      const data = await response.json()
      if (response.ok === false || data.status !== 'ok' || !Array.isArray(data.candidates)) {
        throw new Error('Could not load subscribed candidates.')
      }
      setCandidates(dedupeCandidates(data.candidates))
      setPerSelectionPayment(data.payment_details === 'per_selection')
      setReadErrors(errors => ({ ...errors, book: '' }))
    } catch {
      setReadErrors(errors => ({ ...errors, book: 'Could not load subscribed candidates.' }))
    }
  }, [])

  const refreshBooked = useCallback(async () => {
    try {
      const response = await fetch(`${API_BASE}/public/slots/booked`, { cache: 'no-store' })
      const data = await response.json()
      if (response.ok === false || data.status !== 'ok' || !Array.isArray(data.slots)) {
        throw new Error('Could not load confirmed slots.')
      }
      setBooked(data.slots)
      setBookedDetailsWithheld(Boolean(data.details_withheld))
      setHasBookedSnapshot(true)
      setReadErrors(errors => ({ ...errors, confirmed: '' }))
    } catch {
      setReadErrors(errors => ({ ...errors, confirmed: 'Could not load confirmed slots.' }))
    }
  }, [])

  const refresh = useCallback(async () => {
    setLoading(true)
    await Promise.all([refreshCandidates({ force: true }), refreshBooked()])
    setLoading(false)
  }, [refreshCandidates, refreshBooked])

  useEffect(() => { refresh() }, [refresh])
  useEffect(() => () => {
    if (slotPreview) URL.revokeObjectURL(slotPreview)
    if (sessionPreview) URL.revokeObjectURL(sessionPreview)
  }, [slotPreview, sessionPreview])

  async function parseScreenshot(file) {
    if (!file) { setParsedSlot(null); setAiExtraction(null); setAiBlocked(''); return }
    setParsing(true); setError(''); setSuccess(''); setAiExtraction(null); setAiBlocked(''); setTimezoneConfirmedIst(false)
    // Named before it is sent, so the node reading it can be followed while
    // the upload is still in flight.
    const run = beginInviteAnalysis()
    try {
      // Try AI extraction first
      const fd = new FormData(); fd.append('file', file); fd.append('analysis_id', run.id)
      const res = await fetch(`${API_BASE}/public/slots/extract-invite-ai`, { method: 'POST', body: fd })
      const data = await res.json()

      if (res.ok && data.status === 'ok' && data.data) {
        const ext = data.data
        setAiExtraction(ext)

        // Check if it's a payment screenshot
        if (ext.is_payment_screenshot) {
          applyInviteCompany('')
          setAiBlocked('This looks like a payment screenshot. Please upload the interview invite screenshot here.')
          setParsedSlot(null)
          run.finish(data.analysis, { ok: false, failureLabel: 'Not an invite' })
          setParsing(false)
          return
        }
        // Check if it doesn't look like an invite
        if (ext.looks_like_interview_invite === false) {
          applyInviteCompany('')
          setAiBlocked('This image does not look like an interview invite.')
          setParsedSlot(null)
          run.finish(data.analysis, { ok: false, failureLabel: 'Not an invite' })
          setParsing(false)
          return
        }

        // What was read. The date and times are filled only when read
        // confidently, and never over what the candidate has typed.
        const slot = {}
        const fixedDate = fixPastYear(ext.interview_date)
        const readStart = normalizeTo12h(ext.start_time || ext.time || '')
        const readEnd = normalizeTo12h(ext.end_time || ext.time_end || '')
        const confident = inviteSlotConfident(ext)
        if (fixedDate) slot.date = fixedDate
        if (readStart) slot.time = readStart
        if (readEnd) slot.time_end = readEnd
        if (ext.meeting_platform) slot.platform = ext.meeting_platform
        if (ext.technology) slot.technology = ext.technology
        if (ext.technology && !technology && !userEditedFields.technology) {
          setTechnology(ext.technology)
        }
        // The reader is asked for the company and returns it only when the invite
        // names one. Empty clears an earlier reading; a typed company stays.
        const readCompany = (ext.company && ext.company.name) || (typeof ext.company === 'string' ? ext.company : '')
        applyInviteCompany(readCompany)
        setInviteReadName(String(ext.candidate_name || '').trim())
        const roundMissing = Array.isArray(ext.missing_fields) && ext.missing_fields.includes('interview_round')
        const readRound = roundMissing ? '' : roundFromInvite(ext.interview_round)
        if (readRound && !roundChosenManually.current) {
          setInterviewRound(readRound)
          slot.interview_round = readRound
        }

        console.log('[Invite extraction]', { raw: ext, mapped: slot, confident })
        setParsedSlot(slot)
        if (!userEditedFields.date) setManualDate(confident ? (fixedDate || '') : '')
        if (!userEditedFields.time) setManualTime(confident ? readStart : '')
        if (!userEditedFields.time_end) setManualEnd(confident ? readEnd : '')
        run.finish(data.analysis)
        setParsing(false)
        return
      }
      // The AI read produced nothing usable. The fallback parser below runs on
      // no AI node, so the status stops naming one while it reads.
      run.detach()
    } catch (e) {
      console.warn('AI extraction failed, falling back to OCR:', e)
      run.detach()
    }

    // Fallback to existing OCR endpoint. It reads a date and a time, never a
    // company, so nothing is filled and the candidate types it.
    applyInviteCompany('')
    try {
      const fd2 = new FormData(); fd2.append('file', file)
      const res2 = await fetch(`${API_BASE}/public/slots/parse-screenshot`, { method: 'POST', body: fd2 })
      const data2 = await res2.json()
      if (!res2.ok) {
        setParsedSlot(null); setError('Auto-read failed — enter date & time manually.')
        run.finish(null, { ok: false, failureLabel: 'Could not read' })
        return
      }
      const slot = data2.slot || null
      // Normalize all times to 12h format and fix wrong year
      if (slot) {
        if (slot.date) slot.date = fixPastYear(slot.date)
        if (slot.time) slot.time = normalizeTo12h(slot.time)
        if (slot.time_end) slot.time_end = normalizeTo12h(slot.time_end)
      }
      setParsedSlot(slot)
      const fallbackRound = roundFromInvite(slot?.interview_round)
      if (!roundChosenManually.current) {
        setInterviewRound(fallbackRound)
      }
      // The fallback reader is not cross-checked, so nothing it found is
      // filled: the candidate enters the date and times.
      setManualDate(''); setManualTime(''); setManualEnd('')
      run.finish(null)
    } catch {
      setParsedSlot(null); setError('Network error while reading screenshot')
      run.finish(null, { ok: false, failureLabel: 'Could not read' })
    }
    finally { setParsing(false) }
  }

  async function onSlotFileChange(file) {
    if (slotPreview) URL.revokeObjectURL(slotPreview)
    setSlotFile(file || null); setParsedSlot(null); setManualDate(''); setManualTime(''); setManualEnd(''); setTimezoneConfirmedIst(false); setSuccess(''); setAiExtraction(null); setAiBlocked(''); setUserEditedFields({})
    if (!roundChosenManually.current) setInterviewRound('')
    setInviteReadName(''); setInviteNameChecked(false)
    applyInviteCompany('')
    resetInviteAnalysis()
    if (file) { setSlotPreview(URL.createObjectURL(file)); await parseScreenshot(file) }
    else setSlotPreview('')
  }

  async function onSessionFileChange(file) {
    if (sessionPreview) URL.revokeObjectURL(sessionPreview)
    setSessionFile(file || null)
    if (file) setSessionPreview(URL.createObjectURL(file)); else setSessionPreview('')
  }

  // Attaching payment screenshots starts their analysis, exactly as attaching
  // the invite does. There used to be a Save step in between, and a candidate
  // who attached both receipts but never pressed "Save 2" was told to "Attach
  // the payment screenshot" beside the two screenshots they had attached.
  async function analysePaymentScreenshots(files) {
    const screenshots = [...(files || [])].filter(Boolean)
    if (!screenshots.length) return
    if (!paymentUploadReady) {
      setError(roundWise ? 'Enter the client name and phone number first.' : 'Enter the client name first.')
      return
    }
    setBusy(true); setError(''); setSuccess(''); setPaymentRejected([]); setPaymentAnalysing(true)
    // The screenshot the form was asking for has arrived.
    setMissingField(current => (current === 'payment' ? '' : current))
    const run = beginPaymentAnalysis()
    try {
      const fd = new FormData()
      fd.append('name', effectiveName)
      // The proof is stored under the booking it belongs to. Sending only the
      // name filed every round-wise receipt as profile service, and
      // /bookings/confirm — which looks the proof up in the round-wise context,
      // by candidate id or phone — could then never find it.
      fd.append('service_type', serviceType)
      fd.append('candidate_id', selected?.id || '')
      if (roundWise) fd.append('phone', roundWisePhone.trim())
      else if (profilePhoneAsked) fd.append('verify_phone', profilePhoneAsked)
      if (effectiveTechnology) fd.append('technology', effectiveTechnology)
      if (interviewRound) fd.append('interview_round', interviewRound)
      // Every screenshot goes in one request; ids already saved are sent back
      // so instalments uploaded across several attempts still add together.
      screenshots.forEach(f => fd.append('files', f))
      fd.append('existing_proof_ids', paymentProofIds.join(','))
      fd.append('analysis_id', run.id)
      const res = await fetch(`${API_BASE}/public/slots/payment-proof`, { method: 'POST', body: fd })
      // Not res.json(): a 502 from the proxy arrives as HTML, and parsing it
      // threw into the bare catch below, which called it a network fault. That
      // is the same misreport that hid a working booking on the confirm path.
      const data = await readApiResponse(res)
      // The response is the final word on which node read the screenshots,
      // refused ones included.
      run.finish(data?.analysis, { ok: res.ok, failureLabel: 'Not verified' })
      const rejected = data.rejected || []
      // Named by position, never by file name. The server reports refusals in
      // upload order, so each one takes the next matching screenshot -- two
      // files a phone gave the same name still get their own numbers.
      const taken = new Set()
      setPaymentRejected(rejected.map(item => {
        const index = screenshots.findIndex((f, i) => f.name === item.filename && !taken.has(i))
        if (index >= 0) taken.add(index)
        return { message: item.message, position: screenshots.length > 1 && index >= 0 ? index + 1 : 0 }
      }))
      if (!res.ok) {
        // The per-screenshot reasons are already listed against the files they
        // belong to. Repeating one of them as a page-level alert showed the
        // same sentence twice on one screen, once with a filename and once
        // without, which reads as two problems.
        const duplicated = rejected.some(item => item.message && item.message === data.message)
        if (!rejected.length || !duplicated) setError(data.message || 'Payment upload failed')
        return
      }
      setPaymentProofIds(data.proof_ids || [])
      setPaymentTotals(data)
      // Every accepted screenshot keeps the AI reading the backend already ran.
      setPaymentAiResults(current => [
        ...current,
        ...(data.ai_extractions || []).filter(ai => ai && ai.is_payment_screenshot),
      ])
      if ((data.proof_ids || []).length) {
        const nodes = data?.analysis?.state === 'done' ? data.analysis.analysed_by || [] : []
        setPaymentAnalysedBy(current => [...new Set([...current, ...nodes.filter(Boolean)])])
      }
    } catch (err) {
      // Only a fetch that never got an answer is a network fault. Anything
      // else says what it was, rather than sending the payer to check their
      // connection over a receipt the server actually refused. With no Save
      // step to press again, trying again means attaching again.
      setError(err instanceof TypeError ? 'Network error — attach the screenshot again.' : (err?.message || 'Payment upload failed'))
      // No answer names no node: the upload's own error says what happened.
      run.finish(null, { ok: false, failureLabel: 'Upload failed' })
    }
    finally { setBusy(false); setPaymentAnalysing(false) }
  }

  // Clear the message the moment that field is satisfied, rather than leaving
  // it up until the next Confirm. Otherwise the form still says "enter the
  // client name" while the name is being typed into the box beside it.
  useEffect(() => {
    if (!missingField) return
    const satisfied = {
      name: serviceType === 'round_wise' ? !!effectiveName : !!selected,
      phone: serviceType !== 'round_wise' || !!roundWisePhone.trim(),
      technology: serviceType !== 'round_wise' || !!effectiveTechnology,
      company: companyOk,
      round: !!interviewRound,
      payment: !needsPaymentProof,
      invite: !!slotFile,
    }[missingField]
    if (satisfied) setMissingField('')
  }, [missingField, effectiveName, selected, serviceType, roundWisePhone, effectiveTechnology,
      companyOk, interviewRound, needsPaymentProof, slotFile])

  async function submitBook(ev) {
    ev.preventDefault()
    if (parsing) {
      setError('Please wait until invite reading is complete.')
      return
    }
    // Validate down the form, and stop at the first thing that is missing.
    //
    // This was one OR across every rule: it flagged all of them at once, said
    // nothing about any of them, and left the browser to pick where to go --
    // which meant Interview round, the only control carrying `required`, even
    // with the three fields above it empty. Being told to select a round while
    // the name box is blank is not an explanation of what to do next.
    //
    // The rules themselves are unchanged; they are only ordered and reported
    // one at a time, in the order the fields appear: the invite is the first
    // field, because reading it fills the ones below it. Payment sits
    // after the candidate details deliberately:
    // what is owed depends on the service type, the round and the candidate,
    // so validating it earlier would judge an amount that is not settled yet.
    const steps = [
      { key: 'invite', ref: inviteRef, ok: !!slotFile },
      { key: 'name', ref: nameRef, fallbackRef: nameFieldRef,
        ok: serviceType === 'round_wise' ? !!effectiveName : !!selected },
      { key: 'invite_name', ref: nameRef, fallbackRef: nameFieldRef,
        ok: !inviteMismatch || inviteNameChecked },
      { key: 'phone', ref: phoneRef,
        ok: serviceType !== 'round_wise' || !!roundWisePhone.trim() },
      { key: 'technology', ref: technologyRef,
        ok: serviceType !== 'round_wise' || !!effectiveTechnology },
      { key: 'company', ref: companyRef, ok: companyOk },
      { key: 'round', ref: roundRef, ok: !!interviewRound },
      // Confirm is always enabled (owner, 24 Nov), so what used to keep it
      // disabled is checked here instead: a date and time to book, and a
      // payment that has finished verifying.
      { key: 'when', ref: whenRef, ok: !!bookingSlot && !endBeforeStart && !isPastDate },
      { key: 'payment', ref: paymentRef, ok: !needsPaymentProof && !paymentAnalysing },
    ]
    const firstMissing = steps.find(step => !step.ok)
    if (firstMissing) {
      // The message goes beside the field, and nowhere else. Putting it in the
      // page-level alert as well said the same thing twice on one screen, once
      // with the field in front of it and once without.
      setMissingField(firstMissing.key)
      setError('')
      focusField(firstMissing.ref?.current ? firstMissing.ref : firstMissing.fallbackRef || firstMissing.ref)
      return
    }
    setMissingField('')
    if (profilePaymentPending) {
      if (profilePhoneNeeded) {
        setError('Enter the phone number on this profile before confirming.')
        profilePhoneRef.current?.querySelector('input')?.focus()
        return
      }
      setError('Wait for the selected profile’s payment status to load before confirming.')
      return
    }
    if (isPastDate) {
      setError('Interview date is in the past. Please select today or a future date.')
      return
    }
    setBusy(true); setError(''); setSuccess('')
    // Whether the server accepted the booking, so a fault in the code that runs
    // afterwards cannot be reported as a booking failure.
    let booked = false
    try {
      const fd = new FormData()
      fd.append('name', effectiveName)
      fd.append('service_type', serviceType)
      if (bookingSlot?.date) fd.append('date', bookingSlot.date)
      if (bookingSlot?.time) fd.append('time', bookingSlot.time)
      if (bookingSlot?.time_end) fd.append('time_end', bookingSlot.time_end)
      if (bookingSlot?.interview_round) fd.append('interview_round', bookingSlot.interview_round)
      if (effectiveTechnology) fd.append('technology', effectiveTechnology)
      fd.append('company', company.trim())
      if (serviceType === 'round_wise') fd.append('phone', roundWisePhone.trim())
      fd.append('candidate_id', selected?.id || '')
      if (paymentProofIds.length) fd.append('payment_proof_ids', paymentProofIds.join(','))
      // The invite's own time and zone, before conversion, kept beside the
      // booking; the server works the conversion out again itself.
      if (aiExtraction?.source_interview_date && aiExtraction?.source_start_time) {
        fd.append('source_date', aiExtraction.source_interview_date)
        fd.append('source_time', aiExtraction.source_start_time)
        if (aiExtraction.source_end_time) fd.append('source_time_end', aiExtraction.source_end_time)
        if (aiExtraction.source_timezone) fd.append('source_timezone', aiExtraction.source_timezone)
        if (aiExtraction.time_evidence?.source_text) fd.append('source_text', aiExtraction.time_evidence.source_text)
        if (aiExtraction.timezone_status) fd.append('timezone_status', aiExtraction.timezone_status)
        if (timezoneConfirmedIst) fd.append('timezone_confirmed_ist', 'true')
      }
      // Confirmation must be idempotent: a retry or double submit has to resolve
      // to the same booking rather than creating a second one.
      fd.append(
        'idempotency_key',
        [
          effectiveName.trim().toLowerCase(),
          serviceType,
          roundWisePhone.trim(),
          bookingSlot?.date || '',
          bookingSlot?.time || '',
          bookingSlot?.time_end || '',
          bookingSlot?.interview_round || '',
          paymentProofIds.join(','),
        ].join('|'),
      )
      fd.append('file', slotFile)
      // /public/slots/book is retired and answers 410. /bookings/confirm is the
      // only public booking creation boundary.
      // `readApiResponse` rather than `res.json()`: a 502 from the proxy
      // arrives as HTML and `res.json()` throws on it, which the catch below
      // then reported as a network fault. It carries the status into the
      // message instead of inventing a cause.
      const res = await fetch(`${API_BASE}/bookings/confirm`, { method: 'POST', body: fd })
      const data = await readApiResponse(res)
      if (!res.ok) {
        // Every round-wise payment refusal but one names the fee, and the page
        // shows no pricing for round-wise, so it says what to do instead.
        // Verified payments the server found short are not a missing
        // screenshot: asking for one sent the payer to re-upload a receipt
        // already verified. Say the rest of the payment is missing instead.
        const short = data.payment_reason === 'verified_payment_short'
        const paymentMessage = roundWise
          ? (short ? PAYMENT_SHORT_TEXT : 'Upload and verify the payment screenshot to continue.')
          : (data.message || 'Payment required.')
        // The server re-derives the total, and it decides. If it finds the
        // payment short, the upload reopens so the remaining payment can be
        // attached beside the receipts already verified.
        if (data.payment_due && short) {
          setPaymentTotals(current => ({ ...(current || {}), payment_complete: false }))
        }
        setError(data.payment_due ? paymentMessage : (data.message || 'Could not book slot'))
        return
      }
      booked = true
      // The whole form, not only the fields: the invite's result card, the
      // node that read it and both analysis times used to survive a booking
      // and sit under an empty form as if they belonged to the next one.
      resetBookForm()
      // A repeat of a booking that already stands creates nothing; say so
      // rather than "Slot confirmed", which read as a second booking (12 Oct).
      setSuccess(data.already_booked && data.message ? data.message : `Slot confirmed for ${data.candidate?.name || effectiveName}.`)
      // Refresh data first, then switch to confirmed tab after 2 seconds
      await refresh()
      setTimeout(() => { setTab('confirmed'); setSuccess('') }, 2000)
    } catch (err) {
      // Only a fetch that never got an answer is a network error. Everything
      // else -- a body that would not parse, a fault in this handler -- used to
      // be reported as one, which is how a ReferenceError on a line after the
      // booking succeeded came out as "Network error — try again" while the
      // slot existed on the server and the message asked for it again.
      if (booked) {
        setSuccess(`Slot confirmed for ${effectiveName}.`)
        setError('')
      } else if (err instanceof TypeError) {
        setError('Network error — try again')
      } else {
        setError(err?.message || 'Could not book slot')
      }
    }
    finally { setBusy(false) }
  }

  return (
    <div className="sbs-screen">
      <div className="sbs-glow" aria-hidden="true" />
      <div className="sbs-card">
        <header className="sbs-header">
          <div className="sbs-header__text">
            <h1 className="sbs-header__title">Book Interview Slot</h1>
          </div>
          <div className="sbs-header__icon" aria-hidden="true">
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75">
              <rect x="3" y="4" width="18" height="18" rx="3"/>
              <path d="M16 2v4M8 2v4M3 10h18" strokeLinecap="round"/>
            </svg>
          </div>
        </header>

        {/* The common Tabs; ids slot-tab-book / slot-panel-book and
            slot-tab-confirmed / slot-panel-confirmed, as before. */}
        <Tabs
          label="Slot booking"
          className="sbs-tabs"
          idPrefix="slot"
          fill
          value={tab}
          onChange={id => { setTab(id); setError(''); setSuccess('') }}
          tabs={[
            { id: 'book', label: 'Book slot' },
            { id: 'confirmed', label: 'Confirmed slots' },
          ]}
        />

        {!loading && readErrors[tab] && (
          <div className="sbs-body">
            <p className="sbs-alert sbs-alert--error" role="alert">{readErrors[tab]}</p>
            <button type="button" className="sbs-link-btn" onClick={refresh}>Retry loading</button>
          </div>
        )}

        {loading ? (
          <div className="sbs-loading" role="status" aria-label="Loading booking data"><Spinner size={28} /></div>
        ) : tab === 'confirmed' && !hasBookedSnapshot && readErrors.confirmed ? null : tab === 'confirmed' ? (
          /* ── Confirmed slots tab ─────────────────────────── */
          <div className="sbs-body" role="tabpanel" id="slot-panel-confirmed" aria-labelledby="slot-tab-confirmed">
            {/* An interview whose slot has ended with no outcome recorded in Daily
                Ops is not "upcoming": it waits for a status, at the top, until
                one is recorded. Nothing is removed here -- only Daily Ops
                recording the outcome takes a slot off this page. */}
            {awaitingSlots.length > 0 && (
              <section className="sbs-section sbs-section--needs-update" aria-labelledby="sbs-needs-update-title">
                <div className="sbs-step-head">
                  <div>
                    <h2 id="sbs-needs-update-title" className="sbs-step-title">Needs status update</h2>
                    <p className="sbs-step-sub">
                      {awaitingSlots.length} interview{awaitingSlots.length !== 1 ? 's' : ''} ended with no outcome recorded.
                    </p>
                  </div>
                </div>
                <ConfirmedSlotList slots={awaitingSlots} needsUpdate />
              </section>
            )}
            <section className="sbs-section">
              <div className="sbs-step-head">
                <div>
                  <h2 className="sbs-step-title">Upcoming slots</h2>
                  {/* "interviews scheduled" undercounted what the list holds:
                      an assessment is a confirmed slot too, and it sits here
                      beside them. The wording has to cover both. */}
                  <p className="sbs-step-sub">{upcomingSlots.length > 0 ? `${upcomingSlots.length} slot${upcomingSlots.length !== 1 ? 's' : ''} scheduled` : booked.length > 0 ? 'No upcoming slots.' : 'No confirmed slots yet.'}</p>
                </div>
              </div>
              {booked.length === 0 ? (
                <div className="sbs-confirmed-empty">
                  <svg width="36" height="36" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.25" opacity="0.3">
                    <rect x="3" y="4" width="18" height="18" rx="3"/><path d="M16 2v4M8 2v4M3 10h18" strokeLinecap="round"/>
                  </svg>
                  <p>No confirmed slots yet.</p>
                  <button type="button" className="sbs-cta sbs-cta--ready" style={{maxWidth:'200px'}}
                    onClick={() => { setTab('book'); setError(''); setSuccess('') }}>
                    Book a slot
                  </button>
                </div>
              ) : upcomingSlots.length > 0 ? (
                <ConfirmedSlotList slots={upcomingSlots} />
              ) : null}
            </section>
          </div>
        ) : (
          /* ── Book slot tab — direct booking form only ─────── */
          <div className="sbs-body" role="tabpanel" id="slot-panel-book" aria-labelledby="slot-tab-book">
            {/* noValidate: the browser validated only the one control that
                  carried `required` -- Interview round -- so it jumped
                  there past three empty fields above it and said
                  "Please select an item in the list.", which names
                  neither the field nor what to do. Every rule here is
                  the application's. */}
            <form className="sbs-form" noValidate onSubmit={submitBook}>
              {/* The invite is the first field: reading it fills what it can --
                  client name, technology, company, round, date and time -- into
                  the fields below, in the order they are checked: Service type,
                  Client name, Company, Interview round, Interview date, Start and
                  End (IST), the slot about to be booked, Confirm (19 Oct). What
                  was not read with confidence is left empty, never guessed. */}
              <div ref={inviteRef} className="sbs-field">
                <span className="sbs-label">Interview invite screenshot</span>
                <SubmitSlotFileDrop file={slotFile} previewUrl={slotPreview} disabled={busy} busy={parsing} onFile={onSlotFileChange} attachedLabel="Invite screenshot attached" removeLabel="Remove invite screenshot" />
                {missingField === 'invite' && <span className="sbs-hint sbs-hint--warn" role="alert">Attach the interview invite screenshot.</span>}
              </div>

              {/* One line for the read: the node reading the invite while it
                  reads, then "Analysed by <node> in <time>". */}
              {slotFile && inviteAnalysis && (
                <AiNodeProgress analysis={inviteAnalysis} idle="Reading invite…" finishedLabel="Invite read" />
              )}

              {aiBlocked && <div className="sbs-alert sbs-alert--error" role="alert">{aiBlocked}</div>}

              <div className="sbs-field">
                <span className="sbs-label">Service type</span>
                <div className="sbs-select-wrap sbs-select-wrap--custom">
                  <button type="button" className="sbs-select sbs-select--custom" onClick={() => setShowServiceDrop(v => !v)} disabled={busy || parsing}>
                    <span className="sbs-lead">{LAYERS_ICON}<span>{serviceType === "round_wise" ? "Round-wise" : "Profile service"}</span></span>
                    <svg className="sbs-select__arrow" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M6 9l6 6 6-6"/></svg>
                  </button>
                  {showServiceDrop && (
                    <ul className="sbs-dropdown">
                      <li className={`sbs-dropdown__item${serviceType === "round_wise" ? " sbs-dropdown__item--active" : ""}`} onMouseDown={e => e.preventDefault()} onClick={e => { e.stopPropagation(); chooseServiceType("round_wise") }}>Round-wise</li>
                      <li className={`sbs-dropdown__item${serviceType === "profile_service" ? " sbs-dropdown__item--active" : ""}`} onMouseDown={e => e.preventDefault()} onClick={e => { e.stopPropagation(); chooseServiceType("profile_service") }}>Profile service</li>
                    </ul>
                  )}
                </div>
              </div>

              <label ref={nameFieldRef} className="sbs-field sbs-field--client">
                <span className="sbs-label">{serviceType === "round_wise" ? "Client name" : "Subscribed candidate"}</span>
                {serviceType === "round_wise" ? (
                  <input ref={nameRef} className="sbs-input" type="text" value={name} onChange={e => typeClientName(e.target.value)} placeholder="Type client name" disabled={busy || parsing} />
                ) : (
                  <SubscribedCandidatePicker candidates={candidates} value={name} selected={selected} onChoose={chooseProfile} onOpen={refreshCandidates} loading={loading} disabled={busy || parsing} />
                )}
                {serviceType !== "round_wise" && <ProfileCandidateDetails candidate={selected} payment={paymentState} />}
                {serviceType !== "round_wise" && !loading && !candidates.length && missingField !== 'name'
                  ? <span className="sbs-hint sbs-profile-empty" role="status">{NO_SUBSCRIBED_CANDIDATES}</span>
                  : missingField === 'name'
                  ? <span className="sbs-hint sbs-hint--warn" role="alert">{serviceType === "round_wise" ? "Enter the client name for this round." : "Choose the candidate from the list of subscribed Profile Service candidates."}</span>
                  : serviceType === "round_wise" && inviteReadName && !name.trim()
                    ? <span className="sbs-hint sbs-name-offer"><button type="button" className="sbs-link-btn" onClick={e => { e.preventDefault(); typeClientName(inviteReadName) }} disabled={busy || parsing}>{`Use “${inviteReadName}”`}</button></span>
                    : null}
                {!name && inviteMatch?.suggestions.length > 0 && !loading && !readErrors.book && (
                  <span className="sbs-hint sbs-name-offer">
                    <span role="status">{inviteMatch.suggestions.length > 1 ? 'Multiple subscribed candidates match. Choose the candidate on the invite.' : 'Possible match. Check the name before selecting.'}</span>
                    <span className="sbs-candidate-suggestions">
                      {inviteMatch.suggestions.map(candidate => (
                        <button key={candidateOptionKey(candidate)} type="button" className="sbs-link-btn"
                          onClick={e => { e.preventDefault(); chooseProfile(candidate) }} disabled={busy || parsing}>
                          {candidate.name}{candidate.technology ? ` · ${candidate.technology}` : ''}
                        </button>
                      ))}
                    </span>
                  </span>
                )}
                {inviteMismatch && (
                  <span className="sbs-hint sbs-hint--warn sbs-name-check" role={missingField === 'invite_name' ? 'alert' : undefined}>
                    <input
                      type="checkbox"
                      checked={inviteNameChecked}
                      onChange={e => setInviteNameChecked(e.target.checked)}
                      aria-label={`The invite is for ${name}`}
                    />
                    {` The invite is addressed to “${inviteReadName}”, not ${name}. Tick only if it really is for ${name}.`}
                  </span>
                )}
              </label>

              {profilePhoneShown && (
                // Signed out, a profile's payment status is shown to whoever
                // gives a phone number on that profile (11 Dec 2026).
                <label ref={profilePhoneRef} className="sbs-field">
                  <span className="sbs-label">Your phone number <span className="sbs-required" aria-hidden="true">*</span></span>
                  <input
                    className="sbs-input"
                    type="tel"
                    inputMode="tel"
                    autoComplete="tel"
                    value={profilePhone}
                    onChange={e => setProfilePhone(e.target.value)}
                    placeholder="Phone number on your profile"
                    disabled={busy || parsing}
                    aria-describedby="sbs-profile-phone-hint"
                  />
                  <span id="sbs-profile-phone-hint" className={`sbs-hint${selectedPayment?.failed || selectedPayment?.message ? ' sbs-hint--warn' : ''}`} role={selectedPayment?.failed || selectedPayment?.message ? 'alert' : 'status'}>
                    {selectedPayment?.message
                      || (selectedPayment?.failed ? 'This phone number does not match the selected profile.'
                        : profilePhoneVerified ? '✓ This phone number matches the profile.'
                          : selectedPayment?.checking || (profilePhone && !selectedPayment) ? 'Checking…'
                            : 'Enter the phone number on this profile to see its payment status.')}
                  </span>
                </label>
              )}

              {serviceType === "round_wise" && (
                // /bookings/confirm rejects a round-wise booking without a valid
                // phone identity, so it has to be collected here.
                <label ref={phoneRef} className="sbs-field">
                  <span className="sbs-label">Candidate phone <span className="sbs-required" aria-hidden="true">*</span></span>
                  <input
                    className="sbs-input"
                    type="tel"
                    inputMode="tel"
                    value={roundWisePhone}
                    // The phone is the round-wise proof's identity, so changing
                    // it makes a proof already on file belong to someone else.
                    onChange={e => { setRoundWisePhone(e.target.value); resetPaymentProofs() }}
                    placeholder="10-digit phone number"
                    disabled={busy || parsing}
                  />
                  {missingField === 'phone' && <span className="sbs-hint sbs-hint--warn" role="alert">Enter the candidate phone number.</span>}
                </label>
              )}

              {serviceType === "round_wise" && (
                // /bookings/confirm rejects a round-wise booking without a
                // technology and tells the candidate to select one, so there
                // has to be somewhere to select it. The invite fills it in when
                // it names the technology; often it does not.
                <label ref={technologyRef} className="sbs-field">
                  <span className="sbs-label">Technical Designation <span className="sbs-required" aria-hidden="true">*</span></span>
                  <SlotTechnologyPicker
                    options={technologyOptions}
                    value={technology}
                    onChange={value => { setTechnology(value); setUserEditedFields(prev => ({ ...prev, technology: true })) }}
                    disabled={busy || parsing}
                  />
                  {missingField === 'technology' && <span className="sbs-hint sbs-hint--warn" role="alert">Choose the Technical Designation for this interview.</span>}
                </label>
              )}

              {/* Company and round share one row, so a required field more
                  does not make every booking form taller. */}
              <div className="sbs-field-row">
              <label className="sbs-field sbs-field--company">
                <span className="sbs-label">Company <span className="sbs-required" aria-hidden="true">*</span></span>
                <span className="sbs-icon-input">
                  {BUILDING_ICON}
                  <input
                    ref={companyRef}
                    className="sbs-input sbs-input--lead"
                    type="text"
                    value={company}
                    maxLength={120}
                    onChange={e => {
                      companyTypedRef.current = Boolean(e.target.value.trim())
                      setCompany(e.target.value)
                    }}
                    placeholder="e.g. Capgemini"
                    disabled={busy || parsing}
                    aria-label="Company"
                    aria-required="true"
                  />
                </span>
                {/* Short, because this column is half a row: where the name came
                    from, or that the candidate has to supply it. */}
                {missingField === 'company' && <span className="sbs-hint sbs-hint--warn" role="alert">
                  {company.trim() ? `“${company.trim()}” is not a company name.` : 'Enter the company name.'}</span>}
              </label>
              <label className="sbs-field">
                <span className="sbs-label">Interview round <span className="sbs-required" aria-hidden="true">*</span></span>
                <div className={`sbs-select-wrap sbs-icon-input${missingField === 'round' ? ' sbs-select-wrap--required' : ''}`}>
                  {LIST_ICON}
                  <select ref={roundRef} className="sbs-select sbs-select--lead" value={interviewRound} onChange={e => { roundChosenManually.current = true; setInterviewRound(e.target.value) }} disabled={busy || parsing}>
                    <option value="">{slotFile && !parsing ? 'Round not specified' : 'Select round'}</option>
                    {ROUND_OPTIONS.map(r => <option key={r} value={r}>{r}</option>)}
                  </select>
                </div>
                {missingField === 'round' && <span className="sbs-hint sbs-hint--warn" role="alert">Choose the interview round.</span>}
              </label>
              </div>

              <SlotWhenField
                date={manualDate}
                time={manualTime}
                timeEnd={manualEnd}
                onDate={value => { setManualDate(value); setUserEditedFields(f => ({ ...f, date: true })) }}
                onTime={value => { setManualTime(value); setUserEditedFields(f => ({ ...f, time: true })) }}
                onTimeEnd={value => { setManualEnd(value); setUserEditedFields(f => ({ ...f, time_end: true })) }}
                disabled={busy || !showSlotFields}
                waiting={!slotFile || parsing}
                buttonRef={whenRef}
                missing={missingField === 'when'}
              >
                {missingField === 'when' && (
                  <span className="sbs-hint sbs-hint--warn" role="alert">{isPastDate ? 'Interview date is in the past. Please select today or a future date.' : endBeforeStart ? 'End time is before the start time.' : 'Enter the interview date and time.'}</span>
                )}
                {/* Only what needs doing: what the reader could not settle, and a
                    date or time that cannot be booked. */}
                {showSlotFields && (aiExtraction?.warnings?.length > 0 || (!inviteConfident && !bookingSlot) || isPastDate || endBeforeStart || timezoneNote || timezoneConfirmable) && (
                  <div className="sbs-slot-hints">
                    {timezoneNote && <span className="sbs-hint sbs-hint--timezone">{timezoneNote}</span>}
                    {!inviteConfident && !bookingSlot && (
                      <span className="sbs-hint sbs-hint--warn">
                        {parsedSlot?.date || parsedSlot?.time
                          ? 'The invite could not be read with confidence. Enter the date and time (IST).'
                          : 'No date or time found on the invite. Enter them (IST).'}
                      </span>
                    )}
                    {aiExtraction?.warnings?.map((w, i) => <span key={i} className="sbs-hint sbs-hint--warn">{w}</span>)}
                    {timezoneConfirmable && (
                      <span className="sbs-hint">
                        <button type="button" className="sbs-link-btn" onClick={e => { e.preventDefault(); confirmInviteTimeIsIst() }} disabled={busy || parsing}>
                          {`The invite is in IST: use ${inviteSourceRange}`}
                        </button>
                      </span>
                    )}
                    {isPastDate && <span className="sbs-hint sbs-hint--warn">Interview date is in the past. Please select today or a future date.</span>}
                    {endBeforeStart && <span className="sbs-hint sbs-hint--warn">End time is before the start time. Check it.</span>}
                  </div>
                )}
              </SlotWhenField>

              {/* Amber only when payment needs attention: a screenshot was
                  refused, or the sequence is asking for one. Otherwise this is
                  an ordinary field, and a verified payment gets the same green
                  result the invite does. */}
              {profilePaymentPending && !profilePhoneShown && (selectedPayment?.error ? (
                <div className="sbs-alert sbs-alert--error" role="alert">
                  Could not check the booking payment status.{' '}
                  <button type="button" className="sbs-link-btn" onClick={() => retryProfilePayment(value => value + 1)}>Retry</button>
                </div>
              ) : <p className="sbs-hint" role="status">Checking payment status…</p>)}

              {(paymentRequired || profileReminder) && (
                <div className={`sbs-pay-card${paymentRejected.length || missingField === 'payment' ? ' sbs-pay-card--warn' : ''}`}>
                  <div ref={paymentRef} className="sbs-pay-head">
                    <span>{roundWise ? 'Payment' : 'Payment due'}</span>
                    <span className="sbs-pay-head__end">
                      {/* A profile balance is what this candidate actually owes,
                          so it keeps its figure. */}
                      {!roundWise && (
                        <strong>{paymentAmountDue == null ? '—' : `₹${paymentAmountDue.toLocaleString('en-IN')}`}</strong>
                      )}
                    </span>
                  </div>
                  {/* Why the card is here: a later slot waits for the balance; the
                      first may be booked now, with the balance as a reminder. */}
                  {profileLocked && !paymentComplete && (
                    <span className="sbs-hint sbs-hint--warn" role="status">{lockedText}</span>
                  )}
                  {/* No "₹X payment pending." line under it: the header beside
                      it already shows the amount due (owner, 24 Nov). */}
                  {/* The same flow as the invite below: upload, the node reading
                      it, then the result. Nothing waits to be saved. */}
                  {!paymentComplete && (
                    <>
                      {paymentUploadReady && !paymentAnalysing && !balanceWithheld &&
                        (roundWise ? paymentRequirement?.payment_required === true : profileBalance > 0) &&
                        <CompanyUpi key={profileId || roundWisePhone} api={API_BASE} />}
                      {/* Split payments are normal here — one screenshot per
                          transfer, and the AI totals them for this booking. */}
                      {/* No label: the header above already names this, and a
                          second caption for one drop zone was pure height. */}
                      <SubmitSlotFileDrop
                        compact
                        multiple
                        disabled={busy || parsing || !paymentUploadReady}
                        busy={paymentAnalysing}
                        onFiles={analysePaymentScreenshots}
                      />
                      {/* Round-wise only: the phone it waits for is typed just
                          above. Profile Service has no helper line here. */}
                      {!paymentUploadReady && roundWise && (
                        <span className="sbs-hint">Enter the client name and phone number first.</span>
                      )}
                      {missingField === 'payment' && <span className="sbs-hint sbs-hint--warn" role="alert">{paymentAnalysing ? 'Wait for the payment to finish verifying.' : profileLocked ? lockedText : paymentShort ? PAYMENT_SHORT_TEXT : roundWise ? 'Attach the payment screenshot.' : 'Attach a payment screenshot that covers the amount due.'}</span>}
                    </>
                  )}
                  {/* The node reading the screenshots, while they are read. */}
                  {paymentAnalysing && <AiNodeProgress analysis={paymentAnalysis} />}
                  {paymentRejected.map((item, index) => (
                    <span className="sbs-hint sbs-hint--warn" key={index}>
                      {item.position ? `Screenshot ${item.position}: ` : ''}{item.message}
                    </span>
                  ))}
                  {/* A refused upload has no result card to carry its node and
                      time, so they follow the reasons it was refused. */}
                  {!paymentAnalysing && paymentAnalysis?.outcome === 'failure' && (
                    <AiNodeProgress analysis={paymentAnalysis} />
                  )}
                  {paymentProofIds.length > 0 && !paymentAnalysing && (
                    <div className="sbs-detected-compact sbs-pay-result">
                      <span className="sbs-detected-compact__check">✓</span>
                      <span className="sbs-detected-compact__text">
                        {[
                          paymentComplete
                            ? 'Payment verified'
                            : roundWise
                              ? `₹${(paymentTotals?.verified_total || 0).toLocaleString('en-IN')} verified so far`
                              : `₹${(paymentTotals?.verified_total || 0).toLocaleString('en-IN')} verified so far · ₹${(paymentTotals?.remaining_due || 0).toLocaleString('en-IN')} still to upload`,
                          // Every node that verified any instalment; the time and
                          // any failover belong to the upload that just landed.
                          paymentAnalysis?.outcome === 'success'
                            ? analysedByLine(paymentAnalysedBy, analysisSeconds(paymentAnalysis), paymentAnalysis.status?.failed_on)
                            : analysedByLine(paymentAnalysedBy),
                        ].filter(Boolean).join(' · ')}
                      </span>
                      {paymentAiResults.length > 0 && (
                        <div className="sbs-pay-list">
                          {paymentAiResults.map((ai, index) => (
                            <PaymentAiResultCard key={ai.utr_number || ai.transaction_id || index} ai={ai} />
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              )}

              {/* The submit bar: on a phone it is pinned to the bottom of the
                  screen, so Confirm booking and what it answers are always in
                  view, on Android and iPhone alike (owner, 24 Nov). */}
              <div className="sbs-submit-bar">
                {error && <p className="sbs-alert sbs-alert--error" role="alert">{error}</p>}
                {success && <div className="sbs-alert sbs-alert--success sbs-success-anim"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" style={{flexShrink:0}}><path d="M20 6L9 17l-5-5" strokeLinecap="round" strokeLinejoin="round"/></svg><span>{success}</span></div>}

                {/* Always enabled (owner, 24 Nov): a click checks every required
                    field in order, marks the first one missing, and books only
                    when all are valid. */}
                <button type="submit" className="sbs-cta sbs-cta--ready" disabled={busy}>
                  {busy ? <Spinner size={18} /> : parsing ? 'Reading invite...' : 'Confirm booking'}
                </button>
              </div>
            </form>
          </div>
        )}
      </div>
    </div>
  )
}
