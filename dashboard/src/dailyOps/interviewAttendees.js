/**
 * Who can be recorded as an interview's attendee. The staff names live in the
 * server's private people registry, not in this code: every read of
 * GET /candidates/interviews/global carries them (`attendee_options`,
 * `default_attendee`), and Daily Ops hands each answer to `primeInterviewAttendees`.
 *
 * Until the first answer arrives only Tool (the automated attendee, not a
 * person) is offered; the roster has no rows to edit before that answer either.
 */
import { useSyncExternalStore } from 'react'

const INITIAL = Object.freeze({ attendees: Object.freeze(['Tool']), defaultAttendee: '' })

let state = INITIAL
const listeners = new Set()

function subscribe(listener) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

function snapshot() {
  return state
}

/** Take the attendee list from a /candidates/interviews/global answer. */
export function primeInterviewAttendees(data) {
  const list = Array.isArray(data?.attendee_options)
    ? data.attendee_options.filter((name) => typeof name === 'string' && name.trim())
    : []
  if (!list.length) return
  const defaultAttendee = typeof data.default_attendee === 'string' ? data.default_attendee : ''
  if (
    defaultAttendee === state.defaultAttendee
    && list.length === state.attendees.length
    && list.every((name, i) => name === state.attendees[i])
  ) return
  state = Object.freeze({ attendees: Object.freeze([...list]), defaultAttendee })
  listeners.forEach((listener) => listener())
}

/** The current list, outside React (event handlers). */
export function currentInterviewAttendees() {
  return state
}

/** `{ attendees, defaultAttendee }`, re-rendering when the server's list changes. */
export function useInterviewAttendees() {
  return useSyncExternalStore(subscribe, snapshot, snapshot)
}

/** Tests only: back to the state before any answer. */
export function resetInterviewAttendees() {
  state = INITIAL
  listeners.forEach((listener) => listener())
}
