/**
 * The phone's interview card, four rows on one grid (24 Dec 2026):
 *
 *   name | AI / Manual | Call, WhatsApp
 *   company | round | image icon + View
 *   briefcase, job profile
 *   date | time | attendance | feedback
 *
 * jsdom performs no layout, so these hold what renders and that nothing of it
 * reaches a wider screen; the fit was measured in a browser at 320-740px.
 */
import React from 'react'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../context/AuthContext.jsx', () => ({
  useAuth: () => ({ role: 'admin', reference: '', enabled: false }),
}))
vi.mock('../context/ConfirmContext.jsx', () => ({
  useConfirm: () => ({ confirm: vi.fn(async () => true) }),
}))

import { DailyOpsPanel } from './DailyOpsPanel.jsx'

const MOBILE_CSS = readFileSync(join(dirname(fileURLToPath(import.meta.url)), '../styles/mobile.css'), 'utf-8').replace(/\r\n/g, '\n')
const TODAY = '2026-09-28'
const shot = { url: '/media/x.png', original_name: 'invite.png' }
const base = {
  phone: '9000000001', date: TODAY, time: '10:00', time_end: '11:00', interview_round: 'L1',
  interview_company: 'Example Systems', designation_id: 'd', designation: 'Python Developer', interview_attendance_status: '',
}
const ROWS = [
  { ...base, id: 'ai', name: 'Asha Rao', interview_booking_source: 'ai_auto_booked', slot_screenshot_proof: shot },
  { ...base, id: 'man', name: 'Vikram Devi', interview_booking_source: 'candidate_booked' },
  { ...base, id: 'old', name: 'Meera Iyer', interview_booking_source: '', interview_round: '', booking_type: 'Assessment' },
]

function screenWidth(width) {
  vi.stubGlobal('matchMedia', query => {
    const min = /min-width:\s*(\d+)px/.exec(query)
    const max = /max-width:\s*(\d+)px/.exec(query)
    return {
      matches: (!min || width >= Number(min[1])) && (!max || width <= Number(max[1])),
      media: query, addEventListener() {}, removeEventListener() {},
    }
  })
}

const rowOf = name => screen.getByText(name, { selector: 'strong' }).closest('tr')

async function open(width) {
  screenWidth(width)
  render(<DailyOpsPanel />)
  await screen.findByText('Asha Rao', { selector: 'strong' })
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  vi.setSystemTime(new Date(`${TODAY}T06:00:00Z`))
  vi.stubGlobal('fetch', vi.fn(async input => {
    const url = new URL(String(input), 'http://localhost')
    const ended = url.searchParams.has('pending_status')
    const body = /\/interviews\/(daily|monitor)$/.test(url.pathname)
      ? { status: 'ok', interviews: ended ? ROWS.slice(0, 1) : ROWS.slice(1) }
      : { status: 'ok' }
    return { ok: true, status: 200, headers: { get: () => 'application/json' }, json: async () => body }
  }))
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('on a phone', () => {
  it('names both booking sources, and claims none for a booking that recorded none', async () => {
    await open(390)
    expect(rowOf('Asha Rao').querySelector('.ops-booking-source').textContent).toBe('AI')
    expect(rowOf('Vikram Devi').querySelector('.ops-booking-source').textContent).toBe('Manual')
    expect(rowOf('Meera Iyer').querySelector('.ops-booking-source')).toBeNull()
  })

  it('View opens the invitation full screen, not the Edit dialog, and closes', async () => {
    await open(390)
    const view = within(rowOf('Asha Rao')).getByTitle('View booking screenshot for Asha Rao')
    expect(view.textContent).toBe('View')
    expect(view.className).toContain('ops-slot-shot-thumb--compact')
    expect(view.querySelector('svg')).not.toBeNull()

    fireEvent.click(view)
    const dialog = screen.getByRole('dialog', { name: 'Booking screenshot for Asha Rao' })
    expect(dialog.parentElement.className).toContain('ui-proof-viewer--phone-full')
    expect(within(dialog).getByAltText('Interview booking screenshot for Asha Rao').getAttribute('src')).toContain('/media/x.png')
    expect(screen.queryByText('Edit interview slot')).toBeNull()

    fireEvent.click(within(dialog).getByRole('button', { name: 'Close screenshot' }))
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('shows the crossed-out icon alone when the stored file is gone', async () => {
    await open(390)
    const view = within(rowOf('Asha Rao')).getByTitle('View booking screenshot for Asha Rao')
    fireEvent.error(view.querySelector('img'))
    expect(view.querySelectorAll('svg')).toHaveLength(1)
    expect(view.className).toContain('--missing')
  })

  it('keeps Attended and Not attended on a card waiting for its status', async () => {
    await open(390)
    const row = within(rowOf('Asha Rao'))
    expect(row.getByRole('button', { name: 'Mark Asha Rao not attended' })).toBeInTheDocument()
    fireEvent.click(row.getByRole('button', { name: 'Mark Asha Rao attended' }))
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })
})

describe('on a wider screen', () => {
  for (const width of [768, 1440]) {
    it(`draws the thumbnail and the plain source chip at ${width}px`, async () => {
      await open(width)
      const thumb = within(rowOf('Asha Rao')).getByTitle('View booking screenshot for Asha Rao')
      expect(thumb.className).toBe('ops-slot-shot-thumb')
      expect(thumb.querySelector('svg')).toBeNull()
      expect(rowOf('Vikram Devi').querySelector('.ops-booking-source').textContent).toBe('')
    })
  }
})

describe('the grid', () => {
  it('has the four rows, in order', () => {
    expect(MOBILE_CSS.replace(/\s+/g, ' ')).toContain(
      'grid-template-areas: "cand cand cand cand" "comp comp round shot" "job job job job" "date time attn feed";')
  })

  it('gives the date one line where the phone is wide enough to keep the time on one too', () => {
    const dateColumn = width => {
      let value = null
      for (const [, max, body] of MOBILE_CSS.matchAll(/@media \(max-width: (\d+)px\) \{\n([\s\S]*?)\n\}/g)) {
        const date = /--ops-card-date: (\d+)px/.exec(body)
        if (date && width <= Number(max)) value = Number(date[1])
      }
      return value
    }
    expect([440, 430, 425].map(dateColumn)).toEqual([84, 84, 84])
    expect([424, 390, 360].map(dateColumn)).toEqual([70, 70, 70])
    expect(dateColumn(320)).toBe(40)
  })
})
