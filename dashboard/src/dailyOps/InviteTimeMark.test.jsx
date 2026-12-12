/**
 * Daily Ops shows IST. A booking keeps the invite's own time beside it
 * (`interview_time_evidence`), and the roster marks the rows where that adds
 * something: an invite in another zone, a time a person confirmed as IST, and
 * a booked time that is not the invite's time in IST.
 */
import React from 'react'
import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { InviteTimeMark, inviteTimeEvidence } from './InterviewRoster.jsx'

afterEach(cleanup)

const TCS = {
  status: 'converted', source_timezone: 'UTC', source_timezone_written: 'UTC',
  source_date: '2026-12-08', source_start: '07:00', source_end: '07:30',
  ist_date: '2026-12-08', ist_start: '12:30', ist_end: '13:00',
}

describe('the invite\'s own time beside an IST booking', () => {
  it('names the zone the invite was in, with what it said', () => {
    render(<InviteTimeMark row={{ date: '2026-12-08', time: '12:30', interview_time_evidence: { ...TCS, booked_matches_conversion: true } }} />)
    const mark = screen.getByRole('img', { name: 'The invite says 7:00 AM – 7:30 AM UTC. Shown here in IST.' })
    expect(mark.textContent).toBe('UTC')
    expect(mark.className).not.toMatch(/--warn/)
  })

  it('says so when what was booked is not the invite\'s time in IST', () => {
    render(<InviteTimeMark row={{ date: '2026-12-08', time: '07:00', interview_time_evidence: { ...TCS, booked_matches_conversion: false } }} />)
    const mark = screen.getByRole('img', { name: /which is 12:30 PM – 1:00 PM IST\. The booked time is different/ })
    expect(mark.textContent).toBe('Check')
    expect(mark.className).toMatch(/ops-invite-zone--warn/)
  })

  it('shows the invite\'s day when converting moved it', () => {
    const mark = inviteTimeEvidence({
      date: '2026-12-09',
      interview_time_evidence: { ...TCS, source_start: '19:00', source_end: '19:30', ist_date: '2026-12-09', ist_start: '00:30', ist_end: '01:00' },
    })
    expect(mark.title).toMatch(/^The invite says .*8.*Dec.*, 7:00 PM – 7:30 PM UTC\./)
  })

  it('records a time a person confirmed as IST', () => {
    const mark = inviteTimeEvidence({
      date: '2026-12-08',
      interview_time_evidence: { status: 'confirmed_ist', source_start: '22:00', source_end: '22:45', booked_matches_conversion: true },
    })
    expect(mark.text).toBe('IST ✓')
    expect(mark.title).toBe('The invite says 10:00 PM – 10:45 PM with no time zone. It was confirmed as IST when booked.')
  })

  it('marks a time booked as IST because the invite wrote no zone', () => {
    const row = {
      date: '2026-12-08',
      interview_time_evidence: {
        status: 'already_ist', zone_assumed: true, source_timezone: 'Asia/Kolkata', source_timezone_written: '',
        source_start: '22:00', source_end: '22:45', booked_matches_conversion: true,
      },
    }
    render(<InviteTimeMark row={row} />)
    const mark = screen.getByRole('img', { name: 'The invite says 10:00 PM – 10:45 PM with no time zone, so it was booked as IST.' })
    expect(mark.textContent).toBe('IST')
    expect(mark.className).not.toMatch(/--warn/)
  })

  it('still warns when a defaulted time was booked at a different clock', () => {
    const mark = inviteTimeEvidence({
      date: '2026-12-08',
      interview_time_evidence: { status: 'already_ist', zone_assumed: true, source_start: '22:00', booked_matches_conversion: false },
    })
    expect(mark.text).toBe('Check')
    expect(mark.mismatch).toBe(true)
  })

  it.each([
    ['an IST invite booked as read', { status: 'already_ist', source_timezone: 'Asia/Kolkata', booked_matches_conversion: true }],
    ['no evidence at all', undefined],
  ])('marks nothing for %s', (_label, evidence) => {
    expect(inviteTimeEvidence({ date: '2026-12-08', interview_time_evidence: evidence })).toBeNull()
  })
})
