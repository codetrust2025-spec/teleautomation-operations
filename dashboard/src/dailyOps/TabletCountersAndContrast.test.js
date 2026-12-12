/**
 * Phase 3 stylesheet contracts. jsdom performs no layout and computes no
 * colours, so these read the shipped stylesheets; the measurements behind them
 * were taken in Chromium (12 Dec):
 *
 * - Daily Ops counters at 768-900px: "Technical issue", "Awaiting new slot" and
 *   three more labels ran past their 77-92px counter into the next one.
 * - The phone bar's red count badge: white on #ef4444, 3.76:1.
 * - Bookings Analytics rank numbers: the plain accent on its own tint, 3.4-4.5:1
 *   for half the palette.
 */
import fs from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'

const read = file => fs.readFileSync(path.resolve(__dirname, '..', file), 'utf8')

function luminance(hex) {
  const [r, g, b] = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map(v => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}
const contrast = (a, b) => {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}
const toHex = rgb => `#${rgb.map(v => Math.round(v).toString(16).padStart(2, '0')).join('')}`
const rgb = hex => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16))
const mix = (a, b, t) => toHex(rgb(a).map((v, i) => v * t + rgb(b)[i] * (1 - t)))

describe('Daily Ops counters on a tablet', () => {
  const css = read('dailyOps.css')
  const block = css.match(/@media \(min-width: 768px\) and \(max-width: 900px\) \{([\s\S]*?)\n\}/)

  it('never makes a counter narrower than its label between 768 and 900px', () => {
    expect(block, 'the tablet counter rule is missing').toBeTruthy()
    expect(block[1]).toMatch(/\.ops-topbar__kpis \.ops-dash-kpi \{ min-width: max-content; \}/)
    expect(block[1]).toMatch(/\.ops-topbar__kpis \{ flex-wrap: wrap; \}/)
  })

  it('comes after the 900px block, so that block cannot squeeze the counters again, and before the phone block', () => {
    const at = css.indexOf(block[0])
    expect(at).toBeGreaterThan(css.lastIndexOf('@media (max-width: 900px)'))
    expect(at).toBeLessThan(css.indexOf('/* ── Phone: Daily Ops, read and worked one-handed'))
  })
})

describe('contrast (WCAG AA, 4.5:1)', () => {
  it('the phone bar badge is red and readable', () => {
    const rule = read('styles/mobile.css').match(/\.m-bottom-nav__badge \{([\s\S]*?)\}/)[1]
    const background = rule.match(/background: (#[0-9a-f]{6})/i)[1]
    expect(background.toLowerCase()).toBe('#dc2626')
    expect(contrast('#ffffff', background)).toBeGreaterThanOrEqual(4.5)
  })

  it('every Bookings Analytics rank number is readable on its own tint', () => {
    const panel = read('bookingsAnalytics/BookingsAnalyticsPanel.jsx')
    const palette = JSON.parse(panel.match(/const PALETTE = (\[[^\]]+\])/)[1].replace(/'/g, '"'))
    const rule = read('bookingsAnalytics/bookingsAnalytics.css').match(/\.ba-rank \{([^}]*)\}/)[1]
    const lift = Number(rule.match(/color: color-mix\(in srgb, var\(--ba-accent\) (\d+)%, var\(--ui-text-strong\)\)/)[1]) / 100
    const tint = Number(rule.match(/background: color-mix\(in srgb, var\(--ba-accent\) (\d+)%, transparent\)/)[1]) / 100
    const strong = read('styles/tokens.css').match(/--ui-text-strong: (#[0-9a-f]{6})/i)[1]
    // The table row the chip sits on, as axe measured it under the 22% tint.
    const row = '#141b24'
    for (const accent of palette) {
      expect(contrast(mix(accent, strong, lift), mix(accent, row, tint)), accent).toBeGreaterThanOrEqual(4.5)
    }
  })
})
