import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import CareerFunnel from './CareerFunnel.jsx'

const zero = {
  enquiries: 0, new_today: 0, qualified: 3, booked: 2, completed: 1, no_show: 1, cohort_paid: 1,
  gross_collected_minor: 2000000, refunds_minor: 0, gateway_fees_minor: 40000, referral_commission_minor: 400000,
  settled_minor: 0, awaiting_settlement_minor: 1960000, payers: 1, net_collected_minor: 2000000,
  company_share_minor: 1600000, company_share_after_fees_minor: 1560000,
}
const dashboard = {
  month: '2026-12', new_today: 2, totals: zero, by_source: { referral: zero }, target_minor: 50000000,
  quotes: { open: 1, outstanding_minor: 300000 }, refunds_due: [], needs_staff: 0,
  capacity: { free_slots_14d: 4, booked_slots_14d: 2, qualified_last_30d: 60, expected_bookings_14d: 28,
    shortfall_14d: 22, waitlisted: 5, consultation_hours_last_30d: 30 },
  pricing: { configured: true, offers: { resume_review: { label: 'Resume review', price_minor: 300000 } },
    plan: { resume_review: { label: 'Resume review', company_share_per_sale_minor: 300000, sales_for_target: 167 } } },
  gateway_configured: true, maintenance: null, slots: [],
}
const page = (n) => ({
  leads: [{ id: `0000000${n}-0000-0000-0000-000000000000`, consented_at: '2026-12-06T05:00:00Z', target_role: `Role ${n}`,
    source: 'whatsapp', status: 'consulted', needs_staff: 0, price_minor: null }],
  total: 51, page: n, page_size: 25, pages: 3,
})

afterEach(() => vi.restoreAllMocks())

describe('CareerFunnel', () => {
  it('shows gateway-based revenue, capacity shortfall and pages through enquiries', async () => {
    const calls = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
      calls.push(String(url))
      const body = String(url).includes('/career-funnel/leads') ? page(Number(new URL(url, 'http://x').searchParams.get('page'))) : dashboard
      return { ok: true, json: async () => body }
    })
    render(<CareerFunnel onClose={() => {}} />)
    expect(await screen.findByText('Company share before expenses')).toBeTruthy()
    expect(screen.getByText(/add 22 slots/)).toBeTruthy()
    expect(await screen.findByText('Role 1')).toBeTruthy()
    fireEvent.click(screen.getByText('Next'))
    await waitFor(() => expect(screen.getByText('Role 2')).toBeTruthy())
    expect(calls.some(url => url.includes('page=2'))).toBe(true)
    fireEvent.click(screen.getAllByText('Open')[0])
    expect(screen.getByText('Send quote and payment link')).toBeTruthy()
  })
})
