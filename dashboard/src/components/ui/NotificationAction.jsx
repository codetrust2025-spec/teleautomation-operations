import React from 'react'
import { Icon } from './Icon.jsx'
import { useMailUnreadCount } from '../../notifications/mailUnread.js'

export const NOTIFICATIONS_VIEW = 'mail-notifications'

/** Open Mail Alerts through the shell's own navigation event. */
function openMailAlerts() {
  window.dispatchEvent(new CustomEvent('teleautomation:navigate', { detail: { view: NOTIFICATIONS_VIEW } }))
}

/** What the bell says out loud: the unread count, in words. */
export function notificationLabel(unread) {
  return unread > 0 ? `Mail Alerts, ${unread} unread` : 'Mail Alerts'
}

/**
 * The common notification action: Daily Ops' header bell (11 Dec 2026
 * mockup), for every page.
 *
 * The bell opens Mail Alerts, where alerts are read and marked read or
 * unread. Its count is the shared unread mail count (`useMailUnreadCount`):
 * the same summary read the sidebar's Mail Alerts badge uses, refreshed by
 * the same mail events, and moved at once when Mail Alerts marks an alert
 * read or unread (it publishes the new count). A failed or refused read
 * leaves the last known count, so the bell never breaks the header. Any
 * unread alert lights the red dot; the number itself is the bell's name
 * ("Mail Alerts, 3 unread").
 *
 * `current` marks it while Mail Alerts is the page on screen. `onOpen`
 * replaces the default navigation (the shell passes its own, which also
 * closes the drawer).
 */
export function NotificationAction({ current = false, onOpen = openMailAlerts }) {
  const unread = useMailUnreadCount()
  return (
    <button
      type="button"
      className={`m-header-icon m-header-bell${current ? ' m-header-icon--current' : ''}`}
      aria-label={notificationLabel(unread)}
      aria-current={current ? 'page' : undefined}
      onClick={() => onOpen()}
    >
      <Icon name="bell" size={21} strokeWidth={2} />
      {unread > 0 && <span className="m-header-icon__dot m-header-icon__dot--alert" aria-hidden="true" />}
    </button>
  )
}
