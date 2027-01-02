/**
 * Active candidates on a phone (15 Dec 2026): at 375x812 the list had ~18px.
 * The designation chips wrapped onto a row each, the filters took the rest, and
 * the sheet was a fixed-height flex column in which only the table could
 * shrink. jsdom performs no layout, so this holds what the fix rests on: the
 * sheet's parts are its direct children, and on phones the chips keep to one
 * sideways-scrolling row and the sheet scrolls as one instead of squeezing the
 * list. The heights were measured in the layout harness at 375/390/440 and
 * desktop (see the PR); captureLayout() writes this render for it.
 */
import React from 'react'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { cleanup, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CandidatesActiveRoster } from './CandidatesActiveRoster.jsx'
import { captureLayout } from '../test/captureLayout.js'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const MOBILE_CSS = fs.readFileSync(path.join(HERE, '../styles/mobile.css'), 'utf8')
  .replace(/\r\n/g, '\n').replace(/\/\*[\s\S]*?\*\//g, '')

/** Every rule inside `@media (max-width: 767px)` blocks, as "selector { body }" text. */
function phoneRules(css) {
  const out = []
  const re = /@media \(max-width: 767px\) \{/g
  let m
  while ((m = re.exec(css))) {
    let depth = 1
    let i = re.lastIndex
    for (; i < css.length && depth > 0; i += 1) {
      if (css[i] === '{') depth += 1
      else if (css[i] === '}') depth -= 1
    }
    out.push(css.slice(re.lastIndex, i - 1))
  }
  return out.join('\n')
}

/** The declarations of the last phone rule whose selector is exactly `selector`. */
function declarations(selector) {
  const rules = phoneRules(MOBILE_CSS)
  const esc = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const found = [...rules.matchAll(new RegExp(`(?:^|\\n)\\s*${esc}\\s*\\{([^}]*)\\}`, 'g'))]
  return found.map((f) => f[1]).join(';')
}

const DESIGNATIONS = [
  'Java Developer', 'Python Developer', 'Data Engineer', 'QA Automation Engineer',
  'DevOps Engineer', 'React Developer', 'SAP BASIS Consultant', 'Data Analyst',
  'Salesforce Developer', '.NET Developer', 'Business Analyst', 'Cloud Engineer',
]

// Synthetic only: the Operations repository is public.
const ROWS = Array.from({ length: 30 }, (_, i) => ({
  id: `synthetic-${i + 1}`,
  name: `Test Candidate ${i + 1}`,
  designation_id: `d${i % DESIGNATIONS.length}`,
  designation: DESIGNATIONS[i % DESIGNATIONS.length],
  task: i % 2 ? 'interview_support' : 'job_support',
  phone: `900000${String(1000 + i).slice(-4)}`,
  date: '2026-12-01',
}))

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(async (url) => ({
    ok: true,
    json: async () => (String(url).includes('/candidates/roster')
      ? { status: 'ok', candidates: ROWS }
      : { status: 'ok', taxonomy: null, can_edit: false }),
  })))
})

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

describe('Active candidates on a phone', () => {
  it('renders the chips, filters and list as the sheet\'s own parts, header first', async () => {
    render(
      <div className="cand-page cand-page--candidates">
        <CandidatesActiveRoster open onClose={() => {}} />
      </div>,
    )
    await screen.findByText('Test Candidate 30')
    const sheet = screen.getByRole('dialog', { name: 'Active candidates' })
    const parts = [...sheet.children].map((el) => el.className)
    expect(parts).toEqual([
      'cand-roster-header',
      'cand-roster-tech-bar',
      'cand-roster-toolbar',
      'cand-roster-table-wrap',
    ])
    const chips = within(screen.getByRole('region', { name: 'Designation summary' })).getAllByRole('button')
    expect(chips).toHaveLength(DESIGNATIONS.length)
    captureLayout('active-roster-phone', document.querySelector('.cand-page'))
  })

  it('keeps the chips to one row that scrolls sideways', () => {
    const bar = declarations('.cand-roster-tech-bar')
    expect(bar).toMatch(/flex-wrap: nowrap/)
    expect(bar).toMatch(/overflow-x: auto/)
    expect(declarations('.cand-roster-tech-chip')).toMatch(/flex: none/)
  })

  it('scrolls the sheet as one instead of shrinking the list, with the header and its close kept in view', () => {
    expect(declarations('.cand-roster-modal')).toMatch(/overflow-y: auto/)
    expect(declarations('.cand-roster-modal > *')).toMatch(/flex-shrink: 0/)
    const wrap = declarations('.cand-roster-table-wrap')
    expect(wrap).toMatch(/flex: none/)
    expect(wrap).toMatch(/overflow: visible/)
    const header = declarations('.cand-roster-header')
    expect(header).toMatch(/position: sticky/)
    expect(header).toMatch(/top: 0/)
  })

  it('leaves tablets and desktop alone: the fix is only in the phone stylesheet', () => {
    const index = fs.readFileSync(path.join(HERE, '../index.css'), 'utf8').replace(/\r\n/g, '\n')
    expect(index).toMatch(/\.cand-roster-table-wrap \{\n?\s*flex: 1;\n?\s*overflow: auto;/)
    expect(index).toMatch(/\.cand-roster-tech-bar \{[^}]*flex-wrap: wrap;/)
  })
})
