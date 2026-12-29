/**
 * On a phone the Edit dialog fills the screen at z-index 3000 (index.css,
 * up to 599px). DarkSelect's menu sat at 1100, so it opened behind the dialog:
 * Attendee and Interview feedback could not be chosen there, and Attended
 * could not be saved from a phone (found while measuring Phase 2, 12 Dec
 * 2026). jsdom does no stacking, so this reads the rules themselves.
 */
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const here = dirname(fileURLToPath(import.meta.url))
const css = name => readFileSync(join(here, '..', name), 'utf-8').replace(/\r\n/g, '\n')

/** The z-index a selector is given inside `@media (max-width: <px>)`, or at top level. */
function zIndexAt(sheet, selector, maxWidth) {
  const found = []
  const media = /@media\s*\(max-width:\s*(\d+)px\)\s*\{([\s\S]*?)\n\}/g
  for (const m of sheet.matchAll(media)) {
    const width = Number(m[1])
    for (const rule of m[2].matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      if (rule[1].split(',').some(s => s.trim() === selector)) {
        const z = /z-index:\s*(\d+)/.exec(rule[2])
        if (z && width >= maxWidth) found.push(Number(z[1]))
      }
    }
  }
  return found.length ? Math.max(...found) : null
}

describe('a DarkSelect menu inside the Edit dialog on a phone', () => {
  it('opens above the full-screen dialog', () => {
    const dialog = zIndexAt(css('index.css'), '.cand-modal-backdrop', 599)
    const menu = zIndexAt(css('dailyOps.css'), '.dark-select__menu', 599)
    expect(dialog, 'the phone dialog has its own stacking level').toBe(3000)
    expect(menu, 'the phone menu has its own stacking level').not.toBeNull()
    expect(menu).toBeGreaterThan(dialog)
  })
})
