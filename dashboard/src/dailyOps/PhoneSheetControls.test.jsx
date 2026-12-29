/**
 * Daily Ops sheets on a phone (25 Dec 2026): what a 440px iPhone showed.
 * Record status left Save status alone on a second line, and the calendar in
 * the Filters sheet hid the last digit of the year behind its arrow. jsdom
 * performs no layout, so this holds the rules; the browser check held the result.
 */
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const CSS = readFileSync(join(dirname(fileURLToPath(import.meta.url)), '../styles/mobile.css'), 'utf-8').replace(/\s+/g, ' ')

/** The declarations of the last rule with exactly this selector. */
const rule = selector => {
  const at = CSS.lastIndexOf(` ${selector} {`)
  return at < 0 ? '' : CSS.slice(CSS.indexOf('{', at) + 1, CSS.indexOf('}', at))
}

describe('Record status', () => {
  it('keeps Full edit, Cancel and Save status on one row', () => {
    const footer = rule('.cand-modal.ops-record-sheet .cand-modal-footer')
    expect(footer).toContain('display: grid; grid-template-columns: auto minmax(0, 1fr) minmax(0, 1.35fr);')
    expect(footer).toContain('env(safe-area-inset-bottom)')
  })
  it('has a finger-sized close button', () => {
    expect(rule('.ops-record-sheet .cand-modal-close')).toContain('width: 44px; height: 44px;')
  })
})

describe('the calendar in the Filters sheet', () => {
  const inSheet = part => rule(`body:has(.ops-filter-sheet) .ops-datepicker__${part}`)
  it('is as wide as the screen allows and scrolls if it must', () => {
    expect(inSheet('popover')).toContain('left: 8px !important; right: 8px;')
    expect(inSheet('popover')).toContain('overflow-y: auto;')
  })
  it('has finger-sized days and presets', () => {
    expect(inSheet('day')).toContain('height: 40px;')
    expect(inSheet('preset')).toContain('height: 40px;')
  })
  it('gives the year room beside its arrow at every phone width', () => {
    expect(CSS).toContain('.ops-datepicker__select--year { flex: 0 0 88px; }')
    expect(inSheet('select--year')).toContain('flex-basis: 80px;')
  })
})

describe('Edit interview slot', () => {
  it('sizes Technical Designation like the fields around it', () => {
    expect(rule('.ops-slot-modal--phone .desig-select__button')).toContain('min-height: 44px; font-size: 16px;')
  })
})
