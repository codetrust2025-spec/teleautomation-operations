/**
 * The rules an interview's status depends on, shared by the roster, its Edit
 * dialog and the Record status sheet: which rounds exist, which bookings have
 * none, the messages that block a save, who can attend. Moved out of
 * InterviewRoster.jsx (Phase 3) unchanged; InterviewRoster.jsx re-exports
 * every name, so importers are unaffected.
 */
import { formatIstCalendarDay } from '../utils/istTime.js'
import { todayIso } from './calendarDates.js'

export const ATTENDEES = ['Nikhila', 'Bhavana', 'Tool']

export const ROUND_MISSING_MESSAGE = 'Interview round is missing. Update the round before changing the status.'
// What a handler sees instead: only an admin sets a round, so "update the
// round" sent them to a field they cannot change (11 Dec 2026).
export const ROUND_MISSING_HANDLER_MESSAGE = 'Interview round is missing. Only an admin can set it: ask an admin to set the round, then record the status.'
export const RESUME_MISSING_MESSAGE = 'Resume is missing. Upload the resume before changing the status.'

// The rounds the server accepts (VALID_INTERVIEW_ROUNDS).
export const INTERVIEW_ROUNDS = ['L1', 'L2', 'HR', 'Final', 'Screening', 'Assessment']
/** Rounds no longer offered (owner, 24 Nov): L3. An interview that already
 *  says L3 still shows it, and keeps it when saved; nothing new is set to it. */
export const RETIRED_INTERVIEW_ROUNDS = ['L3']

// Bookings that hold a slot but are not interviews (23 Nov): the mail agent
// books career consultations and BGV verification calls too. They are kept,
// and have no interview round, so they are never "Needs Review".
export const NON_INTERVIEW_BOOKING_TYPES = ['Career Consultation', 'BGV Verification']

export function isNonInterviewBooking(row) {
  return NON_INTERVIEW_BOOKING_TYPES.includes(String(row?.booking_type || '').trim())
}
/** A booking with no interview round by nature: an assessment or a non-interview. */
export function bookingHasNoRound(row) {
  return String(row?.booking_type || '').trim() === 'Assessment' || isNonInterviewBooking(row)
}

/** The stored round when it is one the server recognises, else ''. */
export function knownRound(row) {
  const raw = String(row?.interview_round || '').trim()
  return INTERVIEW_ROUNDS.includes(raw) || RETIRED_INTERVIEW_ROUNDS.includes(raw) ? raw : ''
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
