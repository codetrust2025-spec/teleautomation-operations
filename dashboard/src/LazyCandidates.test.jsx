/**
 * Candidates is loaded when first needed (Phase 3, performance).
 *
 * Its module and the payout, earnings and expenditure screens behind it were
 * about 40% of the code every page downloaded before showing anything. On 12
 * Dec, opening Daily Ops fetched 825 KB of JavaScript; with Candidates split
 * out, 590 KB. These pin the three things that keep that true and safe: no
 * static import pulls it back into every page, a boundary of its own keeps the
 * shell on screen while it loads, and it is fetched once the opening page is
 * idle so opening Candidates later rarely waits.
 */
import fs from 'node:fs'
import path from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'

const APP = fs.readFileSync(path.resolve(__dirname, 'App.jsx'), 'utf8')

describe('the Candidates page', () => {
  it('is not imported statically by the shell', () => {
    expect(APP).not.toMatch(/^import[^\n]*from '\.\/components\/CandidatesPanel\.jsx'/m)
    expect(APP).toMatch(/import\('\.\/components\/CandidatesPanel\.jsx'\)/)
  })

  it('renders inside a boundary of its own, so the shell stays while it loads', () => {
    expect(APP).toMatch(/view === 'candidates' && <Suspense fallback=\{<PageLoading \/>\}><CandidatesPanel \/><\/Suspense>/)
  })

  it('is fetched once the opening page has been idle a few seconds', () => {
    expect(APP).toMatch(/window\.setTimeout\(\(\) => \{ loadCandidatesPanel\(\)\.catch\(\(\) => \{\}\) \}, PREFETCH_AFTER_MS\)/)
    expect(Number(APP.match(/const PREFETCH_AFTER_MS = (\d+)/)[1])).toBeGreaterThanOrEqual(2000)
  })
})

describe('the module it loads', () => {
  afterEach(() => vi.resetModules())

  it('exports the panel the shell renders', async () => {
    const module = await import('./components/CandidatesPanel.jsx')
    const Panel = module.CandidatesPanel
    // A component React can render: a function, or a memo/forwardRef object.
    expect(typeof Panel === 'function' || (typeof Panel === 'object' && typeof Panel.$$typeof === 'symbol')).toBe(true)
  })
})
