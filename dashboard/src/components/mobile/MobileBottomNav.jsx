import React from 'react'
import { Icon } from '../ui/Icon.jsx'

/**
 * The bottom bar's four pages (11 Dec 2026 mockup), then More. Each is a page
 * the sidebar already has (App.jsx VIEWS), with the sidebar's badge; kept here
 * so the sidebar's list in App.jsx stays the one list of pages.
 */
export const PHONE_NAV = [
  { id: 'daily-ops', label: 'Daily Ops', icon: 'clipboard', badge: 'interviews' },
  { id: 'bookings-analytics', label: 'Analytics', icon: 'chart' },
  { id: 'candidates', label: 'Candidates', icon: 'users', badge: 'works' },
  { id: 'ai-recruitment', label: 'Emails', icon: 'mail', badge: 'gmail-expired' },
]

/**
 * Bottom navigation on a phone (11 Dec 2026 mockup). Four of the shell's own
 * pages and More, which opens the full navigation drawer with every page --
 * nothing here is a destination the sidebar does not already have.
 *
 * items: [{ id, label, icon, badge?, badgeLabel?, badgeTone? }] -- badgeTone
 * 'warning' marks a count of things that are broken rather than new.
 */
export function MobileBottomNav({ items, view, onNavigate, onMore, moreOpen = false }) {
  return (
    <nav className="m-bottom-nav" aria-label="Main">
      {items.map(item => {
        const active = view === item.id
        return (
          <button
            key={item.id}
            type="button"
            className={`m-bottom-nav__item${active ? ' m-bottom-nav__item--active' : ''}`}
            aria-current={active ? 'page' : undefined}
            onClick={() => onNavigate(item.id)}
          >
            <span className="m-bottom-nav__icon" aria-hidden="true">
              <Icon name={item.icon} size={21} strokeWidth={1.9} />
              {item.badge > 0 && <span className={`m-bottom-nav__badge${item.badgeTone ? ` m-bottom-nav__badge--${item.badgeTone}` : ''}`}>{item.badge > 99 ? '99+' : item.badge}</span>}
            </span>
            <span className="m-bottom-nav__label">{item.label}</span>
            {item.badge > 0 && item.badgeLabel && <span className="m-visually-hidden">, {item.badgeLabel}</span>}
          </button>
        )
      })}
      <button
        type="button"
        className={`m-bottom-nav__item${moreOpen ? ' m-bottom-nav__item--active' : ''}`}
        aria-haspopup="dialog"
        aria-expanded={moreOpen}
        onClick={onMore}
      >
        <span className="m-bottom-nav__icon" aria-hidden="true"><Icon name="grid" size={21} strokeWidth={1.9} /></span>
        <span className="m-bottom-nav__label">More</span>
      </button>
    </nav>
  )
}
