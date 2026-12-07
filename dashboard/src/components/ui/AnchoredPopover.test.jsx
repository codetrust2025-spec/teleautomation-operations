/**
 * AnchoredPopover: the one placement every filter popup uses.
 *
 * jsdom performs no layout, so the rects a real browser would measure are
 * given here: the trigger's, and the panel's natural size. What is tested is
 * what the shared code does with them -- where the panel goes, that it stays
 * in the viewport, that it follows the button -- and that each filter popup of
 * the dashboard is placed by it. The real layout (document height, widths) is
 * measured by scripts/layout_harness.py and on the live site.
 */
import React, { useRef } from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AnchoredPopover, fixedContainingBlockOffset, placePopover } from './AnchoredPopover.jsx'
import { DailyOpsFilterMenu } from '../../dailyOps/DailyOpsFilterMenu.jsx'
import { ProfileRoundFilter } from '../../dailyOps/ProfileRoundFilter.jsx'
import { FeedbackStatusFilter } from '../../dailyOps/FeedbackStatusFilter.jsx'
import { DateRangeControl } from '../../bookingsAnalytics/BookingsAnalyticsPanel.jsx'
import { captureLayout } from '../../test/captureLayout.js'

const rect = ({ left, top, width, height }) => ({
  left, top, width, height, right: left + width, bottom: top + height, x: left, y: top, toJSON() {},
})

let rects
let original
let viewport

/** Give elements matching a selector a rect, as a browser would measure it. */
function measure(selector, box) {
  rects.set(selector, box)
}

beforeEach(() => {
  rects = new Map()
  original = HTMLElement.prototype.getBoundingClientRect
  HTMLElement.prototype.getBoundingClientRect = function getRect() {
    for (const [selector, box] of rects) {
      if (this.matches?.(selector)) return rect(typeof box === 'function' ? box() : box)
    }
    return rect({ left: 0, top: 0, width: 0, height: 0 })
  }
  viewport = { width: window.innerWidth, height: window.innerHeight }
})

afterEach(() => {
  cleanup()
  HTMLElement.prototype.getBoundingClientRect = original
  window.innerWidth = viewport.width
  window.innerHeight = viewport.height
})

function setViewport(width, height) {
  window.innerWidth = width
  window.innerHeight = height
}

const px = value => `${Math.round(value)}px`

describe('placePopover', () => {
  const view = { width: 1440, height: 900 }
  const button = rect({ left: 700, top: 120, width: 100, height: 44 })

  it('puts the panel under the button, left edges together', () => {
    expect(placePopover({ anchor: button, panel: { width: 360, height: 330 }, viewport: view }))
      .toEqual({ top: 170, left: 700, placement: 'bottom', maxHeight: null, maxWidth: null })
  })

  it('lines the right edges up for align="end"', () => {
    expect(placePopover({ anchor: button, panel: { width: 360, height: 330 }, viewport: view, align: 'end' }).left)
      .toBe(800 - 360)
  })

  it('opens the other way when the preferred edge runs past the viewport', () => {
    const nearRight = rect({ left: 1300, top: 120, width: 100, height: 44 })
    expect(placePopover({ anchor: nearRight, panel: { width: 360, height: 330 }, viewport: view }).left).toBe(1400 - 360)
    const nearLeft = rect({ left: 20, top: 120, width: 100, height: 44 })
    expect(placePopover({ anchor: nearLeft, panel: { width: 440, height: 330 }, viewport: view, align: 'end' }).left).toBe(20)
  })

  it('shifts sideways into the viewport when neither edge fits', () => {
    const phone = { width: 375, height: 812 }
    const filters = rect({ left: 16, top: 200, width: 124, height: 44 })
    const spot = placePopover({ anchor: filters, panel: { width: 359, height: 330 }, viewport: phone })
    expect(spot.left).toBe(8)
    expect(spot.left + 359).toBeLessThanOrEqual(375 - 8)
    expect(spot.top).toBe(250)
  })

  it('narrows a panel wider than the viewport', () => {
    const spot = placePopover({ anchor: button, panel: { width: 500, height: 200 }, viewport: { width: 320, height: 800 } })
    expect(spot).toMatchObject({ left: 8, maxWidth: 304 })
  })

  it('flips above the button when there is no room below and room above', () => {
    const low = rect({ left: 700, top: 800, width: 100, height: 44 })
    const spot = placePopover({ anchor: low, panel: { width: 360, height: 330 }, viewport: view })
    expect(spot).toMatchObject({ placement: 'top', top: 800 - 6 - 330, maxHeight: null })
  })

  it('caps the height to the roomier side when it fits on neither', () => {
    const spot = placePopover({ anchor: button, panel: { width: 440, height: 1000 }, viewport: view })
    // 900 - 8 (margin) - 164 (button bottom) - 6 (gap)
    expect(spot).toMatchObject({ placement: 'bottom', top: 170, maxHeight: 722 })
  })

  it('stays on screen when the button has scrolled out of view', () => {
    const gone = rect({ left: 700, top: -200, width: 100, height: 44 })
    expect(placePopover({ anchor: gone, panel: { width: 360, height: 330 }, viewport: view }).top).toBe(8)
  })
})

function Harness({ align, children }) {
  const anchorRef = useRef(null)
  return (
    <div>
      <button ref={anchorRef} type="button" className="trigger">Open</button>
      <div className="scroller" style={{ overflow: 'auto' }}>
        <AnchoredPopover anchorRef={anchorRef} align={align} className="panel" role="dialog" aria-label="Panel">
          {children ?? <p>Inside</p>}
        </AnchoredPopover>
      </div>
    </div>
  )
}

describe('useAnchoredPopover', () => {
  it('fixes the panel under its trigger before it is painted', () => {
    setViewport(1440, 900)
    measure('.trigger', { left: 700, top: 120, width: 100, height: 44 })
    measure('.panel', { left: 0, top: 0, width: 360, height: 330 })
    render(<Harness />)
    const panel = screen.getByRole('dialog')
    expect(panel).toHaveClass('ui-popover')
    expect(panel.style.position).toBe('fixed')
    expect(panel.style.top).toBe('170px')
    expect(panel.style.left).toBe('700px')
    expect(panel.style.right).toBe('auto')
    expect(panel.style.bottom).toBe('auto')
    expect(panel.dataset.placement).toBe('bottom')
  })

  it('follows the button on scroll -- the page or any box around it -- and on resize', () => {
    setViewport(1440, 900)
    let top = 120
    measure('.trigger', () => ({ left: 700, top, width: 100, height: 44 }))
    measure('.panel', { left: 0, top: 0, width: 360, height: 330 })
    render(<Harness />)
    const panel = screen.getByRole('dialog')

    top = 60
    fireEvent.scroll(window)
    expect(panel.style.top).toBe('110px')

    top = 30
    fireEvent.scroll(document.querySelector('.scroller'))
    expect(panel.style.top).toBe('80px')

    setViewport(600, 900)
    fireEvent(window, new Event('resize'))
    // 700 + 360 is past 600 - 8; the right edge goes on the button's, then clamped.
    expect(panel.style.left).toBe(px(600 - 8 - 360))
  })

  it('ignores a scroll inside the panel itself', () => {
    setViewport(1440, 900)
    let top = 120
    measure('.trigger', () => ({ left: 700, top, width: 100, height: 44 }))
    measure('.panel', { left: 0, top: 0, width: 360, height: 330 })
    render(<Harness><div className="inner-list" /></Harness>)
    const panel = screen.getByRole('dialog')
    top = 500
    fireEvent.scroll(panel.querySelector('.inner-list'))
    expect(panel.style.top).toBe('170px')
  })

  it('subtracts the offset of a transformed ancestor, which a fixed panel is placed in', () => {
    const outer = document.createElement('div')
    outer.className = 'moved'
    outer.style.transform = 'translateX(100px)'
    const inner = document.createElement('div')
    outer.appendChild(inner)
    document.body.appendChild(outer)
    measure('.moved', { left: 100, top: 40, width: 800, height: 600 })
    expect(fixedContainingBlockOffset(inner)).toEqual({ top: 40, left: 100 })
    expect(fixedContainingBlockOffset(outer)).toEqual({ top: 0, left: 0 })
    outer.remove()
  })
})

/**
 * Every filter popup of the dashboard sits under its own trigger through the
 * shared component -- none is placed by rules of its own any more. The
 * Candidates popup, where the bug was reported, has its own file
 * (candidates/CandidatesFilterPopover.test.jsx), driven through the page.
 */
describe('every filter popup is anchored by the shared component', () => {
  const cases = [
    {
      name: 'Daily Ops Filters',
      render: () => render(<DailyOpsFilterMenu />),
      trigger: '.ops-filter-trigger',
      panel: '.ops-filter-panel',
      gap: 8,
      align: 'end',
    },
    {
      name: 'Daily Ops Profile + Round',
      render: () => render(<ProfileRoundFilter onChange={vi.fn()} />),
      trigger: '.ops-levels-trigger',
      panel: '.ops-profile-round-menu',
      gap: 8,
    },
    {
      name: 'Daily Ops Status',
      render: () => render(<FeedbackStatusFilter onChange={vi.fn()} />),
      trigger: '.ops-levels-trigger',
      panel: '.ops-feedback-filter-menu',
      gap: 8,
    },
    {
      name: 'Bookings Analytics period',
      render: () => render(
        <DateRangeControl presetId="this_month" range={{ from: '2026-12-01', to: '2026-12-31' }} onPreset={vi.fn()} onCustom={vi.fn()} />,
      ),
      trigger: '.ba-control--range',
      panel: '.ba-range__menu',
      gap: 6,
    },
  ]

  for (const item of cases) {
    it(`${item.name}: fixed, under the trigger, inside the viewport`, () => {
      setViewport(1024, 768)
      measure(item.trigger, { left: 600, top: 150, width: 120, height: 36 })
      measure(item.panel, { left: 0, top: 0, width: 300, height: 320 })
      item.render()
      fireEvent.click(document.querySelector(item.trigger))
      const panel = document.querySelector(item.panel)
      expect(panel).not.toBeNull()
      expect(panel).toHaveClass('ui-popover')
      expect(panel.style.position).toBe('fixed')
      expect(panel.style.top).toBe(px(150 + 36 + item.gap))
      expect(panel.style.left).toBe(px(item.align === 'end' ? 720 - 300 : 600))
      captureLayout(`filter-popover-${item.name.toLowerCase().replace(/[^a-z]+/g, '-')}`)
    })
  }
})
