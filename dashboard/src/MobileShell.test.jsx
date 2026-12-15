/**
 * The approved mobile design (11 Dec 2026), through the real shell.
 *
 * On a phone (max-width 767px) the shell adds a bottom bar of its own pages
 * plus More (the full drawer), a header search icon for the page on screen,
 * a bell for Mail Alerts and pull-to-refresh. On a tablet, laptop or desktop
 * none of it is in the page at all: the strict "no change above 767px"
 * requirement is checked here as "no mobile element is rendered", and the
 * stylesheet's rules are checked to sit inside the phone breakpoint.
 *
 * jsdom performs no layout, so what this proves is structure and behaviour;
 * the looks were checked in a real browser at every width.
 */
import React, { useState } from 'react'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('./context/AuthContext.jsx', async (importOriginal) => ({
  ...(await importOriginal()),
  useAuth: () => ({
    enabled: false, authenticated: true, role: 'admin',
    username: 'admin', displayName: 'Operations Admin', logout: () => {},
  }),
}))
vi.mock('./notifications/GlobalNotificationSounds.jsx', () => ({ default: () => null }))
vi.mock('./notifications/mailEventStream.js', async (importOriginal) => ({
  ...(await importOriginal()),
  subscribeMailEvents: () => () => {},
  subscribeNodeActivity: () => () => {},
  subscribeMailStatus: () => () => {},
  getMailStatus: () => 'live',
}))

import App from './App.jsx'
import { ConfirmProvider } from './context/ConfirmContext.jsx'
import { AttendanceProvider } from './attendance/AttendanceContext.jsx'
import { SearchAction } from './components/ui/SearchAction.jsx'
import { MobileSheet } from './components/mobile/MobileSheet.jsx'
import { MobileSectionBar } from './components/mobile/MobileSectionBar.jsx'
import { publishGmailExpired } from './notifications/gmailExpired.js'
import { publishPendingWorkChanged } from './dailyOps/PendingWorksProvider.jsx'

const MOBILE_CSS = fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), 'styles', 'mobile.css'), 'utf8').replace(/\r\n/g, '\n')

function screenWidth(width) {
  vi.stubGlobal('matchMedia', query => {
    const min = query.match(/min-width:\s*(\d+)px/)
    const max = query.match(/max-width:\s*(\d+)px/)
    const matches = (!min || width >= Number(min[1])) && (!max || width <= Number(max[1]))
    return { matches, media: query, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} }
  })
}

const calls = []
function respond(url) {
  const body = String(url).includes('/auth/') ? { enabled: false } : {}
  return {
    ok: true, status: 200,
    headers: new Headers({ 'content-type': 'application/json' }),
    json: async () => body, text: async () => JSON.stringify(body), blob: async () => new Blob([]),
  }
}

beforeEach(() => {
  calls.length = 0
  window.history.replaceState(null, '', '/')
  vi.stubGlobal('fetch', vi.fn(async (url) => { calls.push(new URL(String(url), 'http://localhost')); return respond(url) }))
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

async function openShell() {
  await act(async () => {
    render(<ConfirmProvider><AttendanceProvider><App /></AttendanceProvider></ConfirmProvider>)
  })
}

// The list's own summary: the opening view also reads today's (from = to) for
// its counters, and a refresh reads both.
const summaryCalls = () => calls.filter(url => url.pathname.endsWith('/interviews/global')
  && !(url.searchParams.get('from') && url.searchParams.get('from') === url.searchParams.get('to')))
const title = () => document.querySelector('header.business-header h1').textContent

describe('on a phone', () => {
  beforeEach(() => screenWidth(390))

  it('draws the Emails count as a warning, since it counts Gmail accounts to reconnect, not unread mail', async () => {
    await openShell()
    await act(async () => { publishGmailExpired(2); publishPendingWorkChanged(3) })
    const bar = screen.getByRole('navigation', { name: 'Main' })
    const emails = within(bar).getByRole('button', { name: /^Emails/ })
    const badge = emails.querySelector('.m-bottom-nav__badge')
    expect(badge.textContent).toBe('2')
    expect(badge.className).toContain('m-bottom-nav__badge--warning')
    expect(emails).toHaveAccessibleName(/^Emails\s*, 2 Gmail accounts need reconnecting$/)
    // Other counts keep the ordinary badge.
    const daily = within(bar).getByRole('button', { name: /^Daily Ops/ }).querySelector('.m-bottom-nav__badge')
    expect(daily.textContent).toBe('3')
    expect(daily.className).not.toContain('--warning')
    expect(MOBILE_CSS).toMatch(/\.m-bottom-nav__badge--warning \{ background: #f59e0b; color: #1c1300; \}/)
  })

  it('has a bottom bar of the shell\'s own pages, with More opening the full navigation', async () => {
    await openShell()
    const bar = screen.getByRole('navigation', { name: 'Main' })
    expect(within(bar).getAllByRole('button').map(b => b.querySelector('.m-bottom-nav__label').textContent))
      .toEqual(['Daily Ops', 'Analytics', 'Candidates', 'Emails', 'More'])
    expect(within(bar).getByRole('button', { name: /^Daily Ops/ })).toHaveAttribute('aria-current', 'page')

    await act(async () => { fireEvent.click(within(bar).getByRole('button', { name: /^Analytics/ })) })
    expect(title()).toBe('Bookings Analytics')
    expect(window.location.hash).toBe('#view=bookings-analytics')
    expect(within(bar).getByRole('button', { name: /^Analytics/ })).toHaveAttribute('aria-current', 'page')

    await act(async () => { fireEvent.click(within(bar).getByRole('button', { name: /^Emails/ })) })
    expect(title()).toBe('AI Mail Review')

    const more = within(bar).getByRole('button', { name: 'More' })
    expect(more).toHaveAttribute('aria-expanded', 'false')
    await act(async () => { fireEvent.click(more) })
    expect(more).toHaveAttribute('aria-expanded', 'true')
    expect(document.querySelector('.desktop-sidebar').className).toContain('desktop-sidebar--open')
    // Every page is in the drawer, Data Room and Attendance included.
    const drawer = screen.getByRole('navigation', { name: 'Operations navigation' })
    await act(async () => { fireEvent.click(within(drawer).getAllByRole('button').find(b => b.textContent.startsWith('Data Room'))) })
    expect(title()).toBe('Data Room')
    expect(document.querySelector('.desktop-sidebar').className).not.toContain('desktop-sidebar--open')
  })

  it('searches Daily Ops from the header: the same search the page sends, kept on Back, cleared by Cancel', async () => {
    await openShell()
    expect(screen.queryByRole('textbox', { name: 'Candidate search' })).toBeNull()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Candidate search' })) })
    const field = screen.getByRole('searchbox', { name: 'Candidate search' })
    expect(document.activeElement).toBe(field)
    expect(field).toHaveAttribute('enterkeyhint', 'search')

    await act(async () => { fireEvent.change(field, { target: { value: 'Asha' } }) })
    await waitFor(() => expect(summaryCalls().at(-1).searchParams.get('search')).toBe('Asha'))

    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Close search' })) })
    const toggle = screen.getByRole('button', { name: 'Candidate search (searching "Asha")' })
    await act(async () => { fireEvent.click(toggle) })
    expect(screen.getByRole('searchbox', { name: 'Candidate search' })).toHaveValue('Asha')

    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Cancel' })) })
    await waitFor(() => expect(summaryCalls().at(-1).searchParams.has('search')).toBe(false))
    expect(screen.getByRole('button', { name: 'Candidate search' })).toBeInTheDocument()
  })

  it('opens Mail Alerts from the bell, and its header search is the page\'s own search', async () => {
    await openShell()
    const header = document.querySelector('header.business-header')
    await act(async () => { fireEvent.click(within(header).getByRole('button', { name: /^Mail Alerts/ })) })
    expect(title()).toBe('Mail Alerts')
    expect(within(header).getByRole('button', { name: /^Mail Alerts/ })).toHaveAttribute('aria-current', 'page')
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Search notifications' })) })
    await act(async () => {
      fireEvent.change(screen.getByRole('searchbox', { name: 'Search notifications' }), { target: { value: 'offer' } })
    })
    // The header's search is the page's own: the page asks for what was
    // typed, and draws no box of its own on a phone.
    await waitFor(() => expect(calls.some(url => url.pathname === '/api/mail-monitoring/notifications' && url.searchParams.get('search') === 'offer')).toBe(true))
    expect(document.querySelector('.mail-alerts__search')).toBeNull()
  })

  it('refreshes the page on a pull from the top, and not on a pull that starts lower down', async () => {
    await openShell()
    await waitFor(() => expect(summaryCalls().length).toBeGreaterThan(0))
    const before = summaryCalls().length
    const pull = async (fromY, toY) => {
      const main = document.querySelector('main')
      await act(async () => {
        fireEvent.touchStart(main, { touches: [{ clientX: 100, clientY: fromY }] })
        fireEvent.touchMove(main, { touches: [{ clientX: 100, clientY: toY }] })
        fireEvent.touchEnd(main, { touches: [] })
      })
    }
    // A short pull is not enough.
    await pull(100, 140)
    expect(summaryCalls().length).toBe(before)
    await pull(100, 400)
    await waitFor(() => expect(summaryCalls().length).toBe(before + 1))

    // Scrolled down, a downward swipe is the page scrolling back, not a refresh.
    Object.defineProperty(window, 'scrollY', { value: 300, configurable: true })
    try {
      await pull(100, 400)
      expect(summaryCalls().length).toBe(before + 1)
    } finally {
      Object.defineProperty(window, 'scrollY', { value: 0, configurable: true })
    }
  })
})

describe('resizing between phone and desktop', () => {
  /** A matchMedia whose width can change, telling its listeners as a browser does. */
  function resizableScreen(initial) {
    let width = initial
    const lists = []
    vi.stubGlobal('matchMedia', query => {
      const evaluate = () => {
        const min = query.match(/min-width:\s*(\d+)px/)
        const max = query.match(/max-width:\s*(\d+)px/)
        return (!min || width >= Number(min[1])) && (!max || width <= Number(max[1]))
      }
      const listeners = new Set()
      const list = {
        media: query,
        get matches() { return evaluate() },
        addEventListener: (_, fn) => listeners.add(fn),
        removeEventListener: (_, fn) => listeners.delete(fn),
        addListener: fn => listeners.add(fn),
        removeListener: fn => listeners.delete(fn),
        listeners,
      }
      lists.push(list)
      return list
    })
    return async next => {
      width = next
      await act(async () => { lists.forEach(list => list.listeners.forEach(fn => fn({ matches: list.matches }))) })
    }
  }

  it('keeps the search, the status tab and the view: nothing a page holds is reset', async () => {
    const resize = resizableScreen(390)
    await openShell()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Candidate search' })) })
    await act(async () => { fireEvent.change(screen.getByRole('searchbox', { name: 'Candidate search' }), { target: { value: 'Asha' } }) })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /^Attended/ })) })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Views' })) })
    await act(async () => { fireEvent.click(screen.getByRole('menuitemcheckbox', { name: "Today's interviews" })) })

    await resize(1280)
    expect(screen.queryByRole('navigation', { name: 'Main' })).toBeNull()
    expect(screen.getByRole('textbox', { name: 'Candidate search' })).toHaveValue('Asha')
    expect(screen.getByRole('button', { name: /^Attended/ })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: 'Today' })).toHaveAttribute('aria-pressed', 'true')

    await resize(390)
    expect(screen.getByRole('navigation', { name: 'Main' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Candidate search (searching "Asha")' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Attended/ })).toHaveAttribute('aria-pressed', 'true')
    expect(document.querySelector('.m-section-bar__title-text')).toHaveTextContent("Today's interviews")
  })
})

describe('on a tablet, laptop or desktop', () => {
  for (const width of [768, 1024, 1280, 1920]) {
    it(`renders nothing of the phone design at ${width}px`, async () => {
      screenWidth(width)
      await openShell()
      expect(document.querySelector('[class^="m-"], [class*=" m-"]')).toBeNull()
      expect(screen.queryByRole('navigation', { name: 'Main' })).toBeNull()
      // Daily Ops keeps its own search box and controls row.
      expect(screen.getByRole('textbox', { name: 'Candidate search' })).toBeInTheDocument()
      expect(screen.getByLabelText('Roster controls')).toBeInTheDocument()
    })
  }
})

describe('the phone stylesheet', () => {
  const css = MOBILE_CSS.replace(/\/\*[\s\S]*?\*\//g, '')

  /** Top-level blocks: [prelude, body]. */
  function topLevel(text) {
    const blocks = []
    let depth = 0
    let start = 0
    let prelude = ''
    for (let i = 0; i < text.length; i += 1) {
      if (text[i] === '{') {
        if (depth === 0) { prelude = text.slice(start, i).trim(); start = i + 1 }
        depth += 1
      } else if (text[i] === '}') {
        depth -= 1
        if (depth === 0) { blocks.push([prelude, text.slice(start, i)]); start = i + 1 }
      }
    }
    return blocks
  }

  it('lays nothing out above 767px: every rule is inside a phone-width query', () => {
    const outside = topLevel(css).filter(([prelude]) => {
      if (prelude === '.m-visually-hidden') return false // a utility, used only by phone components
      // Phone-only labels (13 Dec 2026 trim), hidden everywhere else: they
      // hide, they lay nothing out.
      if (prelude.replace(/\s+/g, ' ') === '.cand-tabs__short, .submit-slot-drop-copy__touch') return false
      if (prelude.startsWith('@keyframes')) return false
      const max = prelude.match(/^@media \(max-width: (\d+)px\)$/)
      if (max) return Number(max[1]) > 767
      // Reduced motion only slows the phone components' animations.
      if (prelude === '@media (prefers-reduced-motion: reduce)') return false
      return true
    })
    expect(outside.map(([prelude]) => prelude)).toEqual([])
  })

  it('under reduced motion slows only the phone components\' own animations', () => {
    const reduced = topLevel(css).find(([prelude]) => prelude === '@media (prefers-reduced-motion: reduce)')[1]
    expect(reduced).not.toMatch(/\.(desktop|business|ops|mail|cand|mcp)-/)
  })

  it('keeps form fields at 16px so iOS Safari does not zoom in on focus', () => {
    expect(css).toMatch(/\.m-search-bar__field input \{[^}]*font-size: 16px/)
  })

  it('gives every phone control a 44px touch target', () => {
    for (const selector of ['.m-header-icon', '.m-icon-button', '.m-chip', '.m-menu__item', '.m-sheet__close']) {
      const rule = css.match(new RegExp(`\\n  ${selector.replace('.', '\\.')} \\{([^}]*)\\}`))
      expect(rule, selector).not.toBeNull()
      expect(rule[1], selector).toMatch(/(height|min-height): 44px/)
    }
  })

  it('pads the page and the bottom bar for the home indicator and notch (safe areas)', () => {
    expect(css).toMatch(/\.m-bottom-nav \{[^}]*env\(safe-area-inset-bottom\)/)
    expect(css).toMatch(/\.desktop-body\.business-body \{[^}]*env\(safe-area-inset-bottom\)/)
    expect(css).toMatch(/\.m-sheet__foot \{[^}]*env\(safe-area-inset-bottom\)/)
    expect(css).toMatch(/\.desktop-header\.business-header \{[^}]*env\(safe-area-inset-top\)/)
  })
})

describe('the header search field', () => {
  /** A page whose copy of the text reaches the header one render late, as through the shell. */
  function LaggingPage({ onValue }) {
    const [value, setValue] = useState('')
    const [shown, setShown] = useState('')
    React.useEffect(() => { setShown(value); onValue?.(value) }, [value, onValue])
    return (
      <>
        <SearchAction
          search={{ value: shown, onChange: setValue, placeholder: 'Search', label: 'Search people' }}
          open
          onOpenChange={() => {}}
        />
        <button type="button" onClick={() => setValue('')}>Page reset</button>
      </>
    )
  }

  it('keeps every letter typed, however fast, and still follows the page\'s own reset', async () => {
    render(<LaggingPage />)
    const field = screen.getByRole('searchbox', { name: 'Search people' })
    // Several keystrokes before the page's copy has caught up.
    act(() => {
      fireEvent.change(field, { target: { value: 'F' } })
      fireEvent.change(field, { target: { value: 'Fa' } })
      fireEvent.change(field, { target: { value: 'Far' } })
    })
    await waitFor(() => expect(field).toHaveValue('Far'))
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Page reset' })) })
    await waitFor(() => expect(field).toHaveValue(''))
  })

  it('clears with the clear button and keeps focus in the field', () => {
    render(<LaggingPage />)
    const field = screen.getByRole('searchbox', { name: 'Search people' })
    act(() => { fireEvent.change(field, { target: { value: 'Ravi' } }) })
    act(() => { fireEvent.click(screen.getByRole('button', { name: 'Clear search' })) })
    expect(field).toHaveValue('')
    expect(document.activeElement).toBe(field)
  })
})

describe('the bottom sheet', () => {
  function Harness() {
    const [open, setOpen] = useState(false)
    const [menu, setMenu] = useState(false)
    return (
      <>
        <button type="button" onClick={() => setOpen(true)}>Open filters</button>
        <MobileSheet open={open} title="Filters and sort" onClose={() => setOpen(false)} footer={<button type="button">Apply</button>}>
          <button type="button" aria-expanded={menu} onClick={() => setMenu(value => !value)}>Round</button>
        </MobileSheet>
      </>
    )
  }

  it('is a modal dialog that locks the page, closes on Escape and gives focus back', () => {
    render(<Harness />)
    const opener = screen.getByRole('button', { name: 'Open filters' })
    opener.focus()
    act(() => { fireEvent.click(opener) })
    const dialog = screen.getByRole('dialog', { name: 'Filters and sort' })
    expect(dialog).toHaveAttribute('aria-modal', 'true')
    expect(document.body.style.overflow).toBe('hidden')
    expect(dialog.contains(document.activeElement)).toBe(true)
    act(() => { fireEvent.keyDown(document, { key: 'Escape' }) })
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(document.body.style.overflow).toBe('')
    expect(document.activeElement).toBe(opener)
  })

  it('leaves the first Escape to a menu open inside it', () => {
    render(<Harness />)
    act(() => { fireEvent.click(screen.getByRole('button', { name: 'Open filters' })) })
    act(() => { fireEvent.click(screen.getByRole('button', { name: 'Round' })) })
    act(() => { fireEvent.keyDown(document, { key: 'Escape' }) })
    expect(screen.getByRole('dialog', { name: 'Filters and sort' })).toBeInTheDocument()
  })

  it('closes from its backdrop and its close button', () => {
    render(<Harness />)
    act(() => { fireEvent.click(screen.getByRole('button', { name: 'Open filters' })) })
    act(() => { fireEvent.click(document.querySelector('.m-sheet-backdrop')) })
    expect(screen.queryByRole('dialog')).toBeNull()
    act(() => { fireEvent.click(screen.getByRole('button', { name: 'Open filters' })) })
    act(() => { fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Close' })) })
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})

describe('the list title bar', () => {
  it('names the filter count and offers the quick views as a menu', () => {
    const picked = []
    render(
      <MobileSectionBar
        title="Upcoming interviews"
        count={2}
        updated="Updated 10:58 pm"
        onRefresh={() => picked.push('refresh')}
        onFilters={() => picked.push('filters')}
        filterCount={1}
        menu={[
          { id: 'a', label: 'Pending status (3)', checked: false, onSelect: () => picked.push('pending') },
          { id: 'b', label: 'Reset filters', disabled: true, onSelect: () => picked.push('reset') },
        ]}
        menuLabel="Views"
      />,
    )
    expect(screen.getByRole('heading', { name: 'Upcoming interviews (2)' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }))
    fireEvent.click(screen.getByRole('button', { name: 'Filters and sort, 1 in use' }))
    fireEvent.click(screen.getByRole('button', { name: 'Views' }))
    expect(screen.getByRole('menuitem', { name: 'Reset filters' })).toBeDisabled()
    fireEvent.click(screen.getByRole('menuitemcheckbox', { name: 'Pending status (3)' }))
    expect(picked).toEqual(['refresh', 'filters', 'pending'])
    expect(screen.queryByRole('menu')).toBeNull()
  })
})
