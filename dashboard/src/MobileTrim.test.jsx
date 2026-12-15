/**
 * The mobile trim (13 Dec 2026, owner-approved option B): phone-only layout.
 *
 * jsdom performs no layout and applies no media queries, so these tests hold
 * two things: the markup each phone rule needs is there (labels a card reads,
 * short tab labels that keep the full name), and every rule of the trim is
 * scoped to phones, so 768px and wider cannot change. What phones actually
 * render was measured in Chrome and WebKit at 320-430px (see the PR).
 */
import React from 'react'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import EarningsBreakdown from './candidates/EarningsBreakdown.jsx'
import { SubmitSlotFileDrop } from './pages/SubmitSlotFileDrop.jsx'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const read = file => fs.readFileSync(path.join(HERE, file), 'utf8').replace(/\r\n/g, '\n')
const MOBILE_CSS = read('styles/mobile.css')
const TRIM = MOBILE_CSS.slice(MOBILE_CSS.indexOf('/* ── The mobile trim (13 Dec 2026'))
const strip = css => css.replace(/\/\*[\s\S]*?\*\//g, '')

/** Top-level blocks of a stylesheet: [prelude, body]. */
function blocks(css) {
  const out = []
  let depth = 0, start = 0, prelude = ''
  for (let i = 0; i < css.length; i += 1) {
    if (css[i] === '{') { if (depth === 0) { prelude = css.slice(start, i).trim(); start = i + 1 } depth += 1 }
    else if (css[i] === '}') { depth -= 1; if (depth === 0) { out.push([prelude, css.slice(start, i)]); start = i + 1 } }
  }
  return out
}

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

describe('the trim stylesheet', () => {
  it('is in mobile.css, loaded last', () => {
    expect(TRIM.length).toBeGreaterThan(1000)
    const main = read('main.jsx')
    expect(main.lastIndexOf("import './styles/mobile.css'")).toBeGreaterThan(main.lastIndexOf("import './styles/ui.css'"))
  })

  it('reaches only phones: every block is a max-width query of 767px or less, bar one that hides a phone label', () => {
    const found = blocks(strip(TRIM))
    expect(found.length).toBeGreaterThan(2)
    for (const [prelude, body] of found) {
      if (prelude.startsWith('@media')) {
        expect(prelude).toMatch(/^@media \(max-width: (\d+)px\)$/)
        expect(Number(prelude.match(/(\d+)px/)[1])).toBeLessThanOrEqual(767)
      } else {
        // Outside a phone query: only the phone-only labels, hidden.
        expect(prelude.split(',').map(s => s.trim()).sort()).toEqual(['.submit-slot-drop-copy__touch'])
        expect(body.trim()).toBe('display: none;')
      }
    }
  })

  it('keeps every phone form field at 16px, the size iOS Safari does not zoom into', () => {
    const rule = strip(TRIM).match(/:is\(input:not\([^)]*\), select, textarea\) \{\s*font-size: 16px !important;\s*\}/)
    expect(rule).toBeTruthy()
    // Text-like inputs are covered; checkboxes, radios, sliders and file pickers are not text.
    for (const kind of ['checkbox', 'radio', 'range', 'file']) expect(rule[0]).toContain(`[type="${kind}"]`)
  })

  it('takes the account button out of the phone header; its menu stays in the drawer', () => {
    expect(strip(TRIM)).toMatch(/\.desktop-header\.business-header \.business-header__user-wrap \{ display: none; \}/)
    const app = read('App.jsx')
    const drawer = app.slice(app.indexOf('desktop-sidebar__footer'), app.indexOf('</aside>'))
    expect(drawer).toContain('Change password')
    expect(drawer).toContain('Sign out')
  })
})

describe('Candidates tabs on a phone', () => {
  const module = read('candidates/candidatesModule.jsx')
  it('show "List" and "Pending" while keeping "Candidates" and "Pending Works" in their names', () => {
    // The common Tabs carry the short phone names.
    expect(module).toMatch(/\{ id: "candidates", label: "Candidates", short: "List" \}/)
    expect(module).toMatch(/\{ id: "pending", label: "Pending Works", short: "Pending" \}/)
    // Phones hide the long words without removing them from the name.
    const tabs = read('components/ui/tabs.css')
    const phone = strip(tabs.slice(tabs.indexOf('@media (max-width: 767px)')))
    expect(phone).toMatch(/\.ui-tabs__label--full \{\s*position: absolute;[^}]*clip: rect\(0 0 0 0\)/)
    expect(phone).toMatch(/\.ui-tabs__label--short \{ display: inline; \}/)
  })
})

describe('Earnings on a phone', () => {
  const PERFORMER = {
    name: 'Karthik Fakename', count: 14, completed: 3, revenue_total: 245000, commission_total: 61250,
    auto_earnings_total: 76250, salary_total: 15000, paid_out_total: 40000, net_payable: 36250,
  }
  const LABELS = ['Handler', 'Leads', 'Done', 'Revenue', 'Earnings', 'Salary', 'Current payable', 'Paid out', 'Closing balance', 'Status']

  it('labels every figure on a handler and on Totals, so each card says what it shows', () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve({ status: 'ok', candidates: [] }) })))
    const { container } = render(<EarningsBreakdown stats={{ top_performers: [PERFORMER] }} month="2026-10" formatCurrency={v => `₹${v}`} />)
    const row = container.querySelector('tr.earn-row')
    expect([...row.children].map(td => td.dataset.label)).toEqual(LABELS)
    const foot = container.querySelector('tr.earn-foot')
    expect([...foot.children].map(td => td.dataset.label)).toEqual(['Totals', ...LABELS.slice(1)])
    expect(row.querySelector('[data-label="Closing balance"]').textContent).toContain('36250')
    // Tapping the card still opens the handler's calculation.
    fireEvent.click(row)
    expect(row).toHaveAttribute('aria-expanded', 'true')
    expect(container.querySelector('tr.earn-detail-row')).toBeTruthy()
  })

  it('draws them as cards, the three figures acted on first, with nothing scrolling sideways', () => {
    const rules = strip(TRIM)
    expect(rules).toMatch(/\.earn-section \.earn-table \{ display: block; min-width: 0;/)
    expect(rules).toMatch(/\.earn-section \.earn-table thead \{ display: none; \}/)
    const order = label => Number(rules.match(new RegExp(`td\\[data-label="${label}"\\] \\{ order: (\\d+); \\}`))[1])
    expect(order('Current payable')).toBeLessThan(order('Paid out'))
    expect(order('Paid out')).toBeLessThan(order('Closing balance'))
    expect(order('Closing balance')).toBeLessThan(order('Leads'))
  })
})

describe('Slot Booking on a phone', () => {
  it('says what a tap does, keeping the drop wording for wider screens', () => {
    render(<SubmitSlotFileDrop label="Interview invite screenshot" onFile={() => {}} />)
    const box = screen.getByRole('button', { name: /Drop invite screenshot here/ })
    expect(within(box).getByText('Choose invite screenshot')).toHaveClass('submit-slot-drop-copy__touch')
    expect(within(box).getByText('Drop invite screenshot here')).toHaveClass('submit-slot-drop-copy__desk')
    expect(strip(TRIM)).toMatch(/\.submit-slot-drop-copy__desk \{ display: none; \}\s*\.submit-slot-drop-copy__touch \{ display: inline; \}/)
  })
})

describe('Data Room on a phone', () => {
  it('labels each prompt figure so the table can read as cards, as Offers already do', () => {
    const prompts = read('components/DataRoomPromptsTab.jsx')
    for (const label of ['Title', 'Source', 'Length', 'Preview', 'Actions']) expect(prompts).toContain(`data-label="${label}"`)
    expect(strip(TRIM)).toMatch(/\.dr-page \.dr-prompts-tab \.dr-tab-table thead \{ display: none; \}/)
  })

  it('opens its add / edit dialogs full height, Save pinned at the bottom', () => {
    const rules = strip(TRIM)
    expect(rules).toMatch(/\.dr-modal-backdrop > \.dr-modal \{[^}]*height: 100dvh;/)
    expect(rules).toMatch(/\.dr-modal-backdrop > \.dr-modal \.dr-modal-actions \{[^}]*position: sticky; bottom: 0;/)
  })
})

describe('dialogs and tables on a phone (second pass)', () => {
  const rules = strip(TRIM)
  const labels = (file, expected) => {
    const src = read(file)
    for (const label of expected) expect(src).toContain(`data-label="${label}"`)
  }

  it("labels Everyone's earnings, the roster, Daybreak and the payout history so each reads as cards", () => {
    labels('candidates/candidatesModule.jsx', ['Handler', 'Leads', 'Company', 'Salary', 'Earnings', 'Owed', 'Paid out', 'Status'])
    labels('candidates/CandidatesActiveRoster.jsx', ['Name', 'Designation', 'Task', 'Phone'])
    labels('components/DataRoomDaybreakTab.jsx', ['Select', 'Account', 'Status', 'Details', 'Actions'])
    labels('candidates/PayoutModal.jsx', ['Amount', 'Date', 'Classification', 'Note', 'Proof'])
    expect(rules).toMatch(/\.payout-modal__history \.payout-modal__table thead \{ display: none; \}/)
    expect(rules).toMatch(/\.payout-modal__history \.payout-modal__table td::before \{ content: attr\(data-label\);/)
  })

  it('opens the earnings, roster, expenditure, mail detail and payout dialogs as full-screen sheets', () => {
    expect(rules).toMatch(/\.cand-modal\.cand-earn-modal,/)
    expect(rules).toMatch(/\.payout-modal \{ width: 100% !important; max-width: none !important; height: 100dvh !important;/)
    // The payout sheet scrolls as one, so its history is not a 31px inner scroller.
    expect(rules).toMatch(/\.payout-modal \{ overflow-y: auto !important; \}/)
  })

  it('gives the confirm every page asks through 44px buttons and close', () => {
    expect(read('context/ConfirmContext.jsx')).toContain('CommonModal')
    expect(rules).toMatch(/\.cm-close \{ width: 44px !important; height: 44px !important;/)
    expect(rules).toMatch(/\.cm-footer \.cm-btn \{ min-height: 44px !important;/)
  })

  it('gives the roster its own labelled cards, outranking the compact Candidates cards it sits inside', () => {
    // index.css "Compact cards": .cand-page.cand-page--candidates .cand-table tbody tr.cand-row > td::before { content: none !important }
    const roster = '.cand-page.cand-page--candidates .cand-roster-modal .cand-table tbody tr.cand-row'
    expect(rules).toContain(`${roster} > td::before {\n    content: attr(data-label) !important; display: block !important;`)
    expect(rules).toContain(`${roster} {\n    grid-template-columns: minmax(0, 1fr) auto !important; grid-template-areas: none !important;`)
    expect(read('index.css')).toContain('.cand-page.cand-page--candidates .cand-table tbody tr.cand-row > td::before { content: none !important;')
    expect(read('candidates/CandidatesActiveRoster.jsx')).toMatch(/className=\{`cand-row/)
  })

  it('keeps a short candidate name in Bookings Analytics 44px wide as well as tall', () => {
    expect(rules).toContain('.ba-page .ba-table__name { min-height: 44px !important; min-width: 44px;')
  })

  it('makes the Offers row actions and the empty-list "Add one" link 44px', () => {
    expect(rules).toContain('.dr-page .dr-offers-tab :is(.dr-offer-icon-btn, .dr-offer-actions .cand-btn) { min-width: 44px !important; min-height: 44px !important; }')
    expect(rules).toMatch(/\.cand-table-empty \.cand-link \{ display: inline-flex; align-items: center; min-height: 44px; min-width: 44px;/)
  })

  it('keeps the header search and Mail Alerts icons 44px on the smallest phones', () => {
    // The 360px block shrinks .m-header-icon to 40px; the later, more specific rule wins.
    expect(rules).toMatch(/\.m-header-tools > \.m-header-icon \{ width: 44px; height: 44px; \}/)
    expect(MOBILE_CSS.indexOf('.m-header-tools > .m-header-icon { width: 44px')).toBeGreaterThan(MOBILE_CSS.indexOf('.m-header-icon { width: 40px; height: 40px; }'))
  })

  it('shows every Overview card, so Handler payouts (the way into Everyone\'s earnings) can be reached', () => {
    expect(rules).toMatch(/\.cand-page:not\(\.dr-page\) \.cand-stats \.cand-stat-card:nth-child\(n \+ 5\) \{ display: flex !important; \}/)
  })
})
