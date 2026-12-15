/** The attendee list the dashboard offers is the server's, never its own. */
import { afterEach, describe, expect, it } from 'vitest'
import { currentInterviewAttendees, primeInterviewAttendees, resetInterviewAttendees } from './interviewAttendees.js'

afterEach(() => resetInterviewAttendees())

describe('interview attendees', () => {
  it('offers only Tool, with no default, until the server answers', () => {
    expect(currentInterviewAttendees()).toEqual({ attendees: ['Tool'], defaultAttendee: '' })
  })

  it("takes the list and the default from the interviews read", () => {
    primeInterviewAttendees({ attendee_options: ['Staff One', 'Staff Two', 'Tool'], default_attendee: 'Staff One' })
    expect(currentInterviewAttendees()).toEqual({ attendees: ['Staff One', 'Staff Two', 'Tool'], defaultAttendee: 'Staff One' })
  })

  it('keeps the last list when an answer carries none', () => {
    primeInterviewAttendees({ attendee_options: ['Staff One', 'Tool'], default_attendee: 'Staff One' })
    const before = currentInterviewAttendees()
    primeInterviewAttendees({ status: 'ok' })
    primeInterviewAttendees({ attendee_options: [] })
    primeInterviewAttendees(null)
    expect(currentInterviewAttendees()).toBe(before)
  })

  it('does not replace an identical list, so nothing re-renders for it', () => {
    primeInterviewAttendees({ attendee_options: ['Staff One', 'Tool'], default_attendee: 'Staff One' })
    const before = currentInterviewAttendees()
    primeInterviewAttendees({ attendee_options: ['Staff One', 'Tool'], default_attendee: 'Staff One' })
    expect(currentInterviewAttendees()).toBe(before)
  })
})
