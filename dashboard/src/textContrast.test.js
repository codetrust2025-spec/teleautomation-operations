/**
 * Small grey labels meet WCAG AA contrast (4.5:1) on the dark surfaces they
 * sit on (11 Dec 2026).
 *
 * axe-core found 103 failing labels across the ten pages at 390, 768 and
 * 1440 px, every one a 6-11px grey (#64748b, #667085, #687587, #6f7b8d) at
 * 3.6-4.3:1. Each rule below is read from the stylesheet the app loads and
 * checked against the darkest background axe measured behind it. The
 * real-browser scan is the proof; this keeps a later edit from undoing it.
 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const here = path.dirname(fileURLToPath(import.meta.url))
const css = name => fs.readFileSync(path.join(here, name), 'utf8')

function luminance(hex) {
  const value = hex.replace('#', '')
  const channels = [0, 2, 4].map(i => parseInt(value.slice(i, i + 2), 16) / 255)
    .map(c => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
  return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]
}
const contrast = (a, b) => {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}

/** The colour a rule sets, found by the rule's own text in the file. */
function colourOf(file, selector) {
  const source = css(file)
  const start = source.indexOf(selector)
  expect(start, `${selector} in ${file}`).toBeGreaterThanOrEqual(0)
  const body = source.slice(start, source.indexOf('}', start))
  const match = /(?:^|[;{\s])color:\s*(#[0-9a-fA-F]{6})/.exec(body)
  expect(match, `colour of ${selector}`).toBeTruthy()
  return match[1]
}

// [file, rule as written, darkest background measured behind it]
const RULES = [
  ['businessShell.css', '.business-header__eyebrow {', '#11151d'],
  ['businessShell.css', '.business-sidebar__label {', '#11151d'],
  ['businessShell.css', '.desktop-sidebar__user-role {', '#11151d'],
  ['index.css', '.dr-tab-stat-title {', '#0d111b'],
  ['index.css', '.dr-creds-site-label {', '#0b1020'],
  ['index.css', '.dr-tab-table thead th {', '#0e1119'],
  ['dailyOps.css', '.ops-roster-section-hint{', '#191a20'],
  ['dailyOps.css', '.ops-booking-pie__chart small{margin-top', '#0b111a'],
]

describe('small grey labels', () => {
  it.each(RULES)('%s %s reaches 4.5:1', (file, selector, background) => {
    expect(contrast(colourOf(file, selector), background)).toBeGreaterThanOrEqual(4.5)
  })

  it('the arithmetic matches axe on a colour it failed', () => {
    expect(contrast('#64748b', '#0d111b')).toBeCloseTo(3.96, 1)
  })
})
