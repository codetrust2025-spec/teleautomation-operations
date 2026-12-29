/**
 * The 16 Dec 2026 UI text audit (owner-asked): no page repeats its own name,
 * shows when it last read its data, or explains itself. These scans keep the
 * removed lines out of the shipped code, and keep every stylesheet parseable:
 * one stray "}" left by the filter release silently dropped the rule after it
 * (the mail pages' tools row), and nothing else noticed.
 */
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { dirname, join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import postcss from 'postcss'
import { describe, expect, it } from 'vitest'

const SRC = dirname(fileURLToPath(import.meta.url))

function files(dir, test) {
  return readdirSync(dir).flatMap(name => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return name === 'test' ? [] : files(path, test)
    return test(name) ? [path] : []
  })
}

const SHIPPED = files(SRC, name => /\.jsx?$/.test(name) && !/\.test\.jsx?$/.test(name))
const STYLES = files(SRC, name => name.endsWith('.css'))

// Text that was on screen and said nothing the page did not already show.
const RETIRED = [
  // A last-read time beside Refresh; Refresh's tooltip keeps it.
  /Last updated:/,
  /Last refreshed:/,
  />\s*Updated \{/,
  /\bupdated=\{/,
  /Read from Daybreak/,
  // The page named twice: the shell header names it.
  /Operations AI Control Center/,
  /\{CATEGORY_NAME\[category\]\} Alerts<\/h2>/,
  /title=\{`\$\{CATEGORY_NAME\[category\]\} Alerts`\}/,
  /> workspace</,
  // Explanations and counts said a second time.
  /Click a candidate/,
  /Showing \$\{Math\.min\(TOP_LIMIT/,
  /Handler accounts only/,
  /independent of the main page month filter/,
  /Daybreak runs on its dedicated workers/,
  /All caught up/,
  /No team member has a sign-in/,
  /Interview bell<\/span>/,
]

describe('the UI text audit', () => {
  it('scans the shipped code', () => {
    expect(SHIPPED.length).toBeGreaterThan(100)
    expect(STYLES.length).toBeGreaterThan(20)
  })

  it('keeps the removed headings, timestamps and explanations out', () => {
    const found = []
    for (const path of SHIPPED) {
      const text = readFileSync(path, 'utf8')
      for (const pattern of RETIRED) {
        if (pattern.test(text)) found.push(`${relative(SRC, path)}: ${pattern}`)
      }
    }
    expect(found).toEqual([])
  })

  it('parses every stylesheet, so no stray brace drops the rule after it', () => {
    const broken = []
    for (const path of STYLES) {
      try {
        postcss.parse(readFileSync(path, 'utf8'), { from: path })
      } catch (error) {
        broken.push(`${relative(SRC, path)}:${error.line} ${error.reason}`)
      }
    }
    expect(broken).toEqual([])
  })
})
