/**
 * The common search and notification actions (components/ui/SearchAction.jsx
 * and NotificationAction.jsx) on every page, through the real shell.
 *
 * Daily Ops is the reference: on a phone its header holds a search icon that
 * opens a search bar for the page's own search, and the Mail Alerts bell. Each
 * page with a search now hands it to that one search action and draws no box
 * of its own there; a page with nothing to search shows no search icon; the
 * bell is on every page. Tablets and desktops keep each page's own search box
 * and show neither action (MobileShell.test.jsx: no phone design above 767px).
 *
 * Typing in the header and then widening the window to a desktop shows the
 * page's own box holding the same text: the action searched the page's own
 * search state, the one its list is filtered by.
 *
 * jsdom performs no layout; looks were checked in a real browser.
 */
import React from 'react'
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
import { captureLayout } from './test/captureLayout.js'

let unread = 0
function respond(url) {
  const path = new URL(String(url), 'http://localhost').pathname
  let body = {}
  if (path.includes('/auth/')) body = { enabled: false }
  else if (path.endsWith('/api/mail-monitoring/summary')) body = { summary: { unread, selection_unread: 0, interview_unread: 0 } }
  else if (path.endsWith('/data-room/credentials')) body = { status: 'ok', credentials: { accounts: [], logins: null } }
  else if (path.endsWith('/data-room/daybreak')) body = { status: 'ok', accounts: [], workers: [], daybreak_only: [], counts: {}, reconciliation: {} }
  return {
    ok: true, status: 200,
    headers: new Headers({ 'content-type': 'application/json' }),
    json: async () => body, text: async () => JSON.stringify(body), blob: async () => new Blob([]),
  }
}

/** A matchMedia whose width can change, telling its listeners as a browser does. */
function screenAt(initial) {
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

beforeEach(() => {
  unread = 0
  window.localStorage.clear()
  window.sessionStorage.clear()
  vi.stubGlobal('fetch', vi.fn(async url => respond(url)))
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  window.history.replaceState(null, '', '/')
})

async function openPage(view) {
  window.history.replaceState(null, '', view === 'daily-ops' ? '/' : `/#view=${view}`)
  await act(async () => {
    render(<ConfirmProvider><AttendanceProvider><App /></AttendanceProvider></ConfirmProvider>)
  })
}

const header = () => document.querySelector('header.business-header')
const main = () => document.querySelector('main')

/** Data Room's tabs are buttons named with their count ("Daybreak 0"); open one by its label. */
async function openDataRoomTab(label) {
  const tab = await waitFor(() => [...main().querySelectorAll('.dr-tabs [role="tab"]')].find(button => button.querySelector('.ui-tabs__label')?.textContent === label) || Promise.reject(new Error(`no ${label} tab`)))
  await act(async () => { fireEvent.click(tab) })
}

/**
 * Every page with a search: the view, a Data Room tab where it has one, the
 * search's name, and how to find the page's own box (by its accessible name,
 * or by placeholder where the box has only that).
 */
const SEARCH_PAGES = [
  { view: 'daily-ops', label: 'Candidate search', box: { label: 'Candidate search' } },
  { view: 'bookings-analytics', label: 'Search candidates', box: { label: 'Search candidates' } },
  { view: 'mail-notifications', label: 'Search notifications', box: { label: 'Search notifications' } },
  { view: 'mail-selection', label: 'Search notifications', box: { label: 'Search notifications' } },
  { view: 'mail-interview', label: 'Search notifications', box: { label: 'Search notifications' } },
  { view: 'ai-recruitment', label: 'Search candidate or Gmail account', box: { label: 'Search candidate or Gmail account' } },
  { view: 'candidates', label: 'Search candidates', box: { label: 'Search candidates' } },
  { view: 'data-room', tab: 'Credentials', label: 'Search credentials', box: { label: 'Search credentials' } },
  { view: 'data-room', tab: 'Opportunities', label: 'Search opportunities', box: { placeholder: 'Search name, tech, notes…' } },
  { view: 'data-room', tab: 'Daybreak', label: 'Search accounts', box: { label: 'Search accounts' } },
]
// AI Controls has no search either; it needs a full model summary to render
// at all, so Attendance stands for the pages with nothing to search.
const NO_SEARCH_PAGES = ['attendance']

function pageBox({ label, placeholder }) {
  const inputs = [...main().querySelectorAll('input')]
  return inputs.find(input => (label ? input.getAttribute('aria-label') === label : input.getAttribute('placeholder') === placeholder)) || null
}

const name = page => `${page.view}${page.tab ? ` (${page.tab})` : ''}`
const slug = page => `${page.view}${page.tab ? `-${page.tab.toLowerCase()}` : ''}`
/** The header and the page under it, for scripts/layout_harness.py (a no-op in a normal run). */
const capture = label => captureLayout(label, document.querySelector('.desktop-main'))

async function openSearchPage(page) {
  await openPage(page.view)
  if (page.tab) await openDataRoomTab(page.tab)
  // Candidates arrives on demand.
  await waitFor(() => expect(header().querySelector('.m-header-search-toggle, .m-header-icon')).not.toBeNull())
}

describe('on a phone, every page with a search', () => {
  for (const page of SEARCH_PAGES) {
    it(`${name(page)}: one search, the header's, which is the page's own search`, async () => {
      const resize = screenAt(390)
      await openSearchPage(page)
      const toggle = await waitFor(() => within(header()).getByRole('button', { name: page.label }))
      capture(`phone-${slug(page)}`)
      expect(toggle).toHaveClass('m-header-icon', 'm-header-search-toggle')
      // The page's own box is not drawn: the header's is the only search.
      expect(pageBox(page.box)).toBeNull()

      await act(async () => { fireEvent.click(toggle) })
      const field = within(header()).getByRole('searchbox', { name: page.label })
      expect(field).toHaveFocus()
      await act(async () => { fireEvent.change(field, { target: { value: 'zq' } }) })
      capture(`phone-${slug(page)}-search-open`)
      await act(async () => { fireEvent.click(within(header()).getByRole('button', { name: 'Close search' })) })
      expect(within(header()).getByRole('button', { name: `${page.label} (searching "zq")` })).toBeInTheDocument()

      // Widened to a desktop, the page's own box holds what was typed.
      await resize(1280)
      await waitFor(() => expect(pageBox(page.box)).toHaveValue('zq'))
      expect(header().querySelector('.m-header-search-toggle')).toBeNull()
    })
  }

  for (const view of NO_SEARCH_PAGES) {
    it(`${view}: nothing to search, so no search icon; the bell stays`, async () => {
      screenAt(390)
      await openPage(view)
      await waitFor(() => expect(within(header()).getByRole('button', { name: /^Mail Alerts/ })).toBeInTheDocument())
      capture(`phone-${view}`)
      expect(header().querySelector('.m-header-search-toggle')).toBeNull()
    })
  }
})

describe('the bell on a phone', () => {
  for (const view of [...new Set(SEARCH_PAGES.map(page => page.view)), ...NO_SEARCH_PAGES]) {
    it(`${view}: the Mail Alerts bell with the shared unread count`, async () => {
      unread = 4
      screenAt(390)
      await openPage(view)
      const bell = await waitFor(() => within(header()).getByRole('button', { name: 'Mail Alerts, 4 unread' }))
      expect(bell).toHaveClass('m-header-icon')
      expect(bell.querySelector('.m-header-icon__dot--alert')).not.toBeNull()
      expect(header().querySelectorAll('.m-header-icon__dot--alert')).toHaveLength(1)
    })
  }

  it('opens Mail Alerts and marks itself there', async () => {
    screenAt(390)
    await openPage('candidates')
    await act(async () => { fireEvent.click(within(header()).getByRole('button', { name: /^Mail Alerts/ })) })
    expect(header().querySelector('h1')).toHaveTextContent('Mail Alerts')
    expect(within(header()).getByRole('button', { name: /^Mail Alerts/ })).toHaveAttribute('aria-current', 'page')
  })
})

describe('on a tablet or desktop', () => {
  for (const page of SEARCH_PAGES) {
    it(`${name(page)}: the page keeps its own search box; no header search or bell`, async () => {
      screenAt(1024)
      await openPage(page.view)
      if (page.tab) await openDataRoomTab(page.tab)
      await waitFor(() => expect(pageBox(page.box)).not.toBeNull())
      capture(`desktop-${slug(page)}`)
      expect(header().querySelector('.m-header-icon')).toBeNull()
    })
  }
})
