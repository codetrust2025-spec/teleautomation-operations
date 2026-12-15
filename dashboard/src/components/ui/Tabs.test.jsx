// The one tab bar (owner, 15 Dec 2026): every page's sections, views and
// status lists are components/ui/Tabs.jsx, drawn after the Daily Ops counters.
import React, { useState } from 'react'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { Tabs, tabIds, tabPanelProps } from './Tabs.jsx'

afterEach(cleanup)

const HERE = path.dirname(fileURLToPath(import.meta.url))
const SRC = path.join(HERE, '..', '..')
const read = file => fs.readFileSync(path.join(SRC, file), 'utf8').replace(/\r\n/g, '\n')

function Harness({ tabs, start, ...props }) {
  const [value, setValue] = useState(start ?? tabs[0].id)
  return <Tabs label="Sections" tabs={tabs} value={value} onChange={setValue} {...props} />
}

describe('Tabs', () => {
  it('is a tablist of tabs, the current one selected and the only one in the tab order', () => {
    render(<Harness tabs={[{ id: 'a', label: 'First' }, { id: 'b', label: 'Second' }]} />)
    const list = screen.getByRole('tablist', { name: 'Sections' })
    const [first, second] = within(list).getAllByRole('tab')
    expect(first).toHaveAttribute('aria-selected', 'true')
    expect(first).toHaveAttribute('tabindex', '0')
    expect(second).toHaveAttribute('aria-selected', 'false')
    expect(second).toHaveAttribute('tabindex', '-1')
    fireEvent.click(second)
    expect(second).toHaveAttribute('aria-selected', 'true')
    expect(second).toHaveClass('is-active')
  })

  it('moves with the arrow keys, Home and End, skipping a disabled tab', () => {
    render(<Harness tabs={[{ id: 'a', label: 'A' }, { id: 'b', label: 'B', disabled: true }, { id: 'c', label: 'C' }]} />)
    const [a, , c] = screen.getAllByRole('tab')
    a.focus()
    fireEvent.keyDown(a, { key: 'ArrowRight' })
    expect(c).toHaveAttribute('aria-selected', 'true')
    expect(document.activeElement).toBe(c)
    fireEvent.keyDown(c, { key: 'Home' })
    expect(a).toHaveAttribute('aria-selected', 'true')
    fireEvent.keyDown(a, { key: 'End' })
    expect(c).toHaveAttribute('aria-selected', 'true')
  })

  it('shows a count only where a tab has one, greys a zero and colours it by tone', () => {
    render(<Harness tabs={[
      { id: 'a', label: 'Unread', count: 0 },
      { id: 'b', label: 'Failed', count: 18, tone: 'red' },
      { id: 'c', label: 'Overview' },
    ]} />)
    const [a, b, c] = screen.getAllByRole('tab')
    expect(a.querySelector('.ui-tabs__count')).toHaveClass('ui-tabs__count--zero')
    expect(b.querySelector('.ui-tabs__count').textContent).toBe('18')
    expect(b).toHaveClass('ui-tabs__tab--red')
    expect(c.querySelector('.ui-tabs__count')).toBeNull()
    // The count is part of the tab's name, set apart from the label.
    expect(b).toHaveAccessibleName('Failed 18')
  })

  it('keeps the full name for assistive technology when a phone shows a short one', () => {
    render(<Harness tabs={[
      { id: 'list', label: 'Candidates', short: 'List' },
      { id: 'pending', label: 'Pending Works', short: 'Pending' },
    ]} />)
    const [list, pending] = screen.getAllByRole('tab')
    // "List" is not in "Candidates", so both are read and the visible word is in the name.
    expect(list).toHaveAccessibleName('Candidates List')
    // "Pending" is in "Pending Works": the full name alone, not the word twice.
    expect(pending).toHaveAccessibleName('Pending Works')
    expect(list.querySelector('.ui-tabs__label--short').textContent).toBe('List')
  })

  it('leaves out a hidden tab (a permission the operator lacks)', () => {
    render(<Harness tabs={[{ id: 'a', label: 'Open' }, { id: 'b', label: 'Admin only', hidden: true }]} />)
    expect(screen.getAllByRole('tab')).toHaveLength(1)
    expect(screen.queryByRole('tab', { name: 'Admin only' })).toBeNull()
  })

  it('ties a tab to its panel when given an id prefix', () => {
    render(<>
      <Harness idPrefix="ai" tabs={[{ id: 'AI Management', label: 'AI Management' }, { id: 'Monitoring', label: 'Monitoring' }]} />
      <section {...tabPanelProps('ai', 'AI Management')}>one</section>
    </>)
    const tab = screen.getByRole('tab', { name: 'AI Management' })
    expect(tabIds('ai', 'AI Management')).toEqual({ tab: 'ai-tab-ai-management', panel: 'ai-panel-ai-management' })
    expect(tab).toHaveAttribute('id', 'ai-tab-ai-management')
    expect(tab).toHaveAttribute('aria-controls', 'ai-panel-ai-management')
    expect(screen.getByRole('tabpanel', { name: 'AI Management' })).toHaveTextContent('one')
  })

  it('scrolls the row, never the page, to keep the current tab in view', () => {
    // jsdom lays nothing out: give the row 300px showing of 600, and the last
    // of five tabs a place at 498px, 100px wide (the row's 2px padding after it).
    const patched = []
    const patch = (key, get) => {
      patched.push([key, Object.getOwnPropertyDescriptor(HTMLElement.prototype, key)])
      Object.defineProperty(HTMLElement.prototype, key, { configurable: true, get })
    }
    patch('scrollWidth', function () { return this.getAttribute('role') === 'tablist' ? 600 : 0 })
    patch('clientWidth', function () { return this.getAttribute('role') === 'tablist' ? 300 : 0 })
    patch('offsetLeft', function () { return this.dataset.tab === 'e' ? 498 : 0 })
    patch('offsetWidth', function () { return 100 })
    const scrollIntoView = vi.fn()
    Element.prototype.scrollIntoView = scrollIntoView
    try {
      render(<Harness start="e" tabs={['a', 'b', 'c', 'd', 'e'].map(id => ({ id, label: id }))} />)
      const list = screen.getByRole('tablist')
      // Scrolled to the end, no further, so its far edge no longer fades.
      expect(list.scrollLeft).toBe(600 - 300)
      expect(list).toHaveAttribute('data-more', 'start')
      expect(scrollIntoView).not.toHaveBeenCalled()
    } finally {
      for (const [key, original] of patched.reverse()) {
        if (original) Object.defineProperty(HTMLElement.prototype, key, original)
        else delete HTMLElement.prototype[key]
      }
      delete Element.prototype.scrollIntoView
    }
  })
  it('brings the current tab back into view when counts arrive late, unless the user has swiped', () => {
    // Live, 16 Dec 2026: Interview Related opened on All Alerts, then its
    // counts loaded, the tabs grew, and All Alerts sat half off the row.
    const patched = []
    const patch = (key, get) => {
      patched.push([key, Object.getOwnPropertyDescriptor(HTMLElement.prototype, key)])
      Object.defineProperty(HTMLElement.prototype, key, { configurable: true, get })
    }
    // Every tab is 100px wide, or 140px once it shows a count.
    const width = tab => (tab.querySelector('.ui-tabs__count') ? 140 : 100)
    const tabsOf = list => [...list.querySelectorAll('[role="tab"]')]
    patch('offsetWidth', function () { return this.getAttribute('role') === 'tab' ? width(this) : 0 })
    patch('offsetLeft', function () {
      if (this.getAttribute('role') !== 'tab') return 0
      const all = tabsOf(this.parentElement)
      return all.slice(0, all.indexOf(this)).reduce((sum, tab) => sum + width(tab), 0)
    })
    patch('scrollWidth', function () { return this.getAttribute('role') === 'tablist' ? tabsOf(this).reduce((sum, tab) => sum + width(tab), 0) : 0 })
    patch('clientWidth', function () { return this.getAttribute('role') === 'tablist' ? 300 : 0 })
    try {
      const names = ['a', 'b', 'c', 'd', 'e']
      const bar = counts => <Tabs label="Alerts" value="e" onChange={() => {}} tabs={names.map(id => ({ id, label: id, count: counts ? 7 : undefined }))} />
      const { rerender } = render(bar(false))
      const list = screen.getByRole('tablist')
      expect(list.scrollLeft).toBe(500 - 300)
      rerender(bar(true))
      // 700px of tabs now: scrolled on to the end, the current tab whole again.
      expect(list.scrollLeft).toBe(700 - 300)

      // A row the user swiped stays where they left it when counts change.
      list.scrollLeft = 0
      fireEvent.scroll(list)
      rerender(bar(false))
      expect(list.scrollLeft).toBe(0)
      // Choosing a tab brings it into view again.
      rerender(<Tabs label="Alerts" value="d" onChange={() => {}} tabs={names.map(id => ({ id, label: id }))} />)
      expect(list.scrollLeft).toBe(400 - 300 + 16)
    } finally {
      for (const [key, original] of patched.reverse()) {
        if (original) Object.defineProperty(HTMLElement.prototype, key, original)
        else delete HTMLElement.prototype[key]
      }
    }
  })
})

describe('tabs.css: the Daily Ops look', () => {
  const css = read('components/ui/tabs.css')
  const phone = css.slice(css.indexOf('@media (max-width: 767px)'))
  it('draws the counters\' chip and marks the current tab with its tone and glow', () => {
    expect(css).toMatch(/\.ui-tabs__tab \{[^}]*border: 1px solid rgba\(255, 255, 255, 0\.08\);[^}]*border-radius: 7px;[^}]*background: rgba\(255, 255, 255, 0\.03\);/)
    expect(css).toMatch(/\.ui-tabs__tab\.is-active,[^{]*\{[^}]*border-color: var\(--tab-tone\);[^}]*box-shadow: 0 0 8px rgba\(99, 102, 241, 0\.2\);/)
  })
  it('uses the Daily Ops phone card on phones: 44px, 12px corners, a bar along the current tab\'s foot', () => {
    expect(phone).toMatch(/\.ui-tabs__tab \{[^}]*min-height: 44px;[^}]*border-radius: 12px;/)
    expect(phone).toMatch(/box-shadow: inset 0 -3px 0 var\(--tab-tone\);/)
  })
  it('scrolls sideways instead of wrapping', () => {
    expect(css).toMatch(/\.ui-tabs \{[^}]*flex-wrap: nowrap;[^}]*overflow-x: auto;/)
    expect(css).toMatch(/\.ui-tabs\[data-more="end"\]/)
  })
})

describe('one tab bar across Operations', () => {
  const files = []
  const walk = dir => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name)
      if (entry.isDirectory()) { if (entry.name !== 'node_modules' && entry.name !== 'test') walk(full) }
      else if (/\.jsx?$/.test(entry.name) && !/\.test\./.test(entry.name)) files.push(full)
    }
  }
  walk(SRC)

  it('leaves no page drawing tabs of its own', () => {
    const own = files
      .filter(file => !file.endsWith(path.join('components', 'ui', 'Tabs.jsx')))
      .filter(file => /role=["'{]+tab(list)?["'}]|handleTabListKeys|SegmentedControl/.test(fs.readFileSync(file, 'utf8')))
      .map(file => path.relative(SRC, file))
    expect(own).toEqual([])
  })

  it('reaches every page that has tabs', () => {
    const users = files.filter(file => /<Tabs\b/.test(fs.readFileSync(file, 'utf8'))).map(file => path.relative(SRC, file).replace(/\\/g, '/')).sort()
    expect(users).toEqual([
      'attendance/TeamManagement.jsx',
      'bookingsAnalytics/BookingsAnalyticsPanel.jsx',
      'candidates/ReferrerPaymentAccounts.jsx',
      'candidates/candidatesModule.jsx',
      'components/AiControlsDashboard.jsx',
      'components/DataRoomPanel.jsx',
      'components/MailCategoryPage.jsx',
      'components/MailMonitoringNotifications.jsx',
      'components/RecruitmentMailPanelRedesign.jsx',
      'components/ui/Tabs.jsx',
      'designations/DesignationReviewPanel.jsx',
      'pages/SubmitSlotPage.jsx',
    ])
  })
})
