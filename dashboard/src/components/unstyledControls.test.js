/**
 * Controls must not fall through to browser defaults.
 *
 * Same failure mode aiMailReviewStyles.test.js already documents for the AI
 * nodes pool: the bulk import brought markup without its stylesheet, so class
 * names matched no rule. Nothing in the toolchain treats that as an error, so
 * it only surfaces when someone looks at the page.
 *
 * Three controls were still doing it in production on 2026-08-28, and they were
 * found by measuring rather than reading — walking every sidebar view and
 * collecting elements whose computed style was a browser default (`2px outset`
 * borders, `rgb(240,240,240)` backgrounds, `appearance: auto` on a select):
 *
 *   Mail Alerts      button.mail-clear-all, select (no class)
 *   AI Mail Review   select (no class), the Linked / Pending Gmail tablist
 *
 * Candidates, Slot Booking and Data Room were clean, which is why the fix had
 * to be narrow: whatever restored these four could not disturb screens that
 * were already right.
 *
 * Re-running the same scan after deploying that fix found one more, which no
 * amount of reading would have surfaced: five Daily Ops selects with
 * `appearance: none`, 28px of padding reserved for an arrow, and no arrow.
 * `.ops-roster-control .cand-input` sets the `background:` shorthand and
 * outranks the `select.cand-input` rule that draws the chevron. Same bulk
 * import, same class of bug, and it survived the first pass because a missing
 * background-image is invisible to a scan looking for browser defaults.
 */
import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const SRC = join(dirname(fileURLToPath(import.meta.url)), '..')
const read = (rel) => readFileSync(join(SRC, rel), 'utf8')

// Only rules in the stylesheets main.jsx imports actually ship.
const STYLESHEETS = ['index.css', 'businessShell.css', 'dailyOps.css', 'recruitmentMail.css']
const css = STYLESHEETS.map(read).join('\n')
// The shared filter controls ship with their component (Filters.jsx imports it).
const filtersCss = read('components/ui/filters.css')

const hasRule = (cls) => new RegExp(`\\.${cls.replace(/[-]/g, '\\-')}\\b`).test(css)

describe('controls that shipped without rules', () => {
  it('styles the Download, JSON and Clear all notifications buttons', () => {
    // Since 8 Dec 2026 they share one class, in the Filter panel.
    expect(hasRule('mail-alerts__btn')).toBe(true)
    expect(hasRule('mail-alerts__btn--danger')).toBe(true)
  })

  it('draws the mailbox view tablist with the common Tabs, which style the current tab and space its count', () => {
    // Since 15 Dec 2026 the tabs are components/ui/Tabs.jsx: tabs.css gives the
    // current tab its state and the count its own space, so the list keeps no
    // rules of its own that could disagree.
    expect(hasRule('sot-mailbox-view-tabs')).toBe(true)
    expect(/\.sot-mailbox-view-tabs\s+button/.test(css)).toBe(false)
  })
})

describe('base control styling', () => {
  it('styles a select that carries no class of its own', () => {
    // Both offending selects are written as bare <select> with only an
    // aria-label, so nothing class-based could ever reach them.
    expect(/:where\(select\)\s*\{/.test(css)).toBe(true)
  })

  it('removes the native chevron and draws one back', () => {
    const block = css.split(':where(select) {')[1].split('}')[0]
    expect(block).toContain('appearance: none')
    expect(block).toContain('background-image')
  })

  it('darkens the option popup, which the OS draws white by default', () => {
    expect(/:where\(select\)\s+option\s*\{/.test(css)).toBe(true)
  })

  it('uses zero specificity so existing controls are untouched', () => {
    // :where() means every class rule still wins. Without it this base would
    // override .cand-input and friends and change screens that were correct.
    expect(css).toMatch(/:where\(select\)/)
    expect(css).not.toMatch(/^select\s*\{[^}]*appearance/m)
  })

  it('does NOT add a blanket button base', () => {
    // Measured on the AI Mail Review screen: 72 of 85 buttons are deliberately
    // transparent (icon buttons, nav items, link-style buttons), and the `*`
    // reset sets padding: 0 at the same specificity a :where(button) rule would
    // have. A base button rule would therefore give all 72 a visible box and
    // re-pad them, breaking four screens to fix two. Buttons whose classes were
    // never written get an explicit rule instead.
    expect(/:where\(button\)\s*\{/.test(css)).toBe(false)
  })
})

describe('selects keep a dropdown indicator', () => {
  // Three rules in this codebase set `background:` — the shorthand — on a
  // control whose arrow is drawn with background-image elsewhere. Each one
  // silently erased it, leaving a select with reserved space and no indicator.
  // The pattern is easy to reintroduce, so each fix is pinned here.
  it('restores the chevron the Daily Ops roster rule wipes', () => {
    // .ops-roster-control .cand-input (0,2,0) beats select.cand-input (0,1,1).
    expect(/\.ops-roster-control\s+select\.cand-input\s*\{[^}]*background-image/.test(css)).toBe(true)
  })

  it('restores the chevron the mail detail rule wipes', () => {
    expect(/\.mail-detail\s+select[^{]*\{[^}]*background-image/.test(css)).toBe(true)
  })

  it('gives the shared filter selects (Mail Alerts and every page) a chevron of their own', () => {
    // The native arrow is hidden, so the component draws one; no page rule
    // paints over the select's own background.
    expect(filtersCss).toMatch(/\.ui-filter-select select \{[^}]*appearance: none;/)
    expect(filtersCss).toMatch(/\.ui-filter-select__chevron \{[^}]*position: absolute;/)
    expect(read('components/ui/Filters.jsx')).toContain('className="ui-filter-select__chevron"')
    expect(css).not.toMatch(/\.ui-filter-disclosure__fields > select \{/)
  })
})

describe('the Mail Alerts filters fit their controls', () => {
  it('stacks the filters one per row in the Filter panel, over the list', () => {
    // A row of four selects beside the search clipped "All booking results"
    // between 901px and 1130px; in the panel each has the panel's width.
    const block = css.split('.mail-alerts__toolbar .ui-filter-disclosure__fields {')[1].split('}')[0]
    expect(block).toMatch(/position: absolute;/)
    expect(block).toMatch(/display: grid;/)
    expect(block).not.toMatch(/grid-template-columns/)
  })

  it('ends a search placeholder that does not fit with an ellipsis', () => {
    expect(/\.ui-filter-search input::placeholder[^{]*\{[^}]*text-overflow: ellipsis/.test(filtersCss)).toBe(true)
  })
})

describe('the monitoring page keeps its rules', () => {
  const page = read('components/MailMonitoringNotifications.jsx')
  const structural = [...page.matchAll(/className="([^"{]+)"/g)]
    .flatMap((m) => m[1].split(/\s+/))
    .filter((c) => /^(mail|sot)-/.test(c))

  it('renders at least one structural class to check', () => {
    expect(structural.length).toBeGreaterThan(5)
  })

  it.each([...new Set(structural)])('%s has a rule', (cls) => {
    expect(hasRule(cls)).toBe(true)
  })
})
