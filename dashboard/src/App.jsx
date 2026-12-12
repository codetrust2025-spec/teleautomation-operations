import React, { Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { DailyOpsPanel } from './dailyOps/DailyOpsPanel.jsx'
import { BookingsAnalyticsPanel } from './bookingsAnalytics/BookingsAnalyticsPanel.jsx'
import { DataRoomPanel } from './components/DataRoomPanel.jsx'
import { RecruitmentMailPanel } from './components/RecruitmentMailPanel.jsx'
import { AiControlsDashboard } from './components/AiControlsDashboard.jsx'
import { MailMonitoringNotifications } from './components/MailMonitoringNotifications.jsx'
import { MailCategoryPage } from './components/MailCategoryPage.jsx'
import { ChangePasswordModal } from './components/ChangePasswordModal.jsx'
import { AttendancePanel } from './attendance/AttendancePanel.jsx'
import GlobalNotificationSounds from './notifications/GlobalNotificationSounds.jsx'
import {
  PendingWorksProvider,
  usePendingWorksContextOptional,
} from './dailyOps/PendingWorksProvider.jsx'
import { useMailCategoryUnread, useMailUnreadCount } from './notifications/mailUnread.js'
import { subscribeMailStatus } from './notifications/mailEventStream.js'
import { useGmailExpiredCount } from './notifications/gmailExpired.js'
import { useConfirmedSlotCount } from './notifications/slotBooking.js'
import { useAuth } from './context/AuthContext.jsx'
import { Icon } from './components/ui/Icon.jsx'
import { OperatorPreferenceScope } from './hooks/useOperatorPreference.js'
import { PHONE_QUERY, useMediaQuery } from './utils/useMediaQuery.js'
import { MobilePageProvider, useMobilePageState } from './components/mobile/MobilePage.jsx'
import { MobileHeaderSearch } from './components/mobile/MobileHeaderSearch.jsx'
import { MobileBottomNav, PHONE_NAV } from './components/mobile/MobileBottomNav.jsx'
import { usePullToRefresh } from './components/mobile/usePullToRefresh.js'

// The Operations features currently shipped. Daily Briefing, Mail Audit, Payment
// Reconciliation, BGV Register, Handler Kit and Settings were decommissioned;
// their panels and backend routes are gone, not hidden, so there is no view id
// left for them to be reached through.
// Ordered the way the day runs: what needs doing now, then what has come in,
// then the records behind it. Attendance and Slot Booking sit last, after the
// records, as the two pages opened least from here.
const VIEWS = [
  // One line icon per section, always drawn: the icon names the section and
  // the badge beside it carries any count. (Daily Ops and Mail Alerts used to
  // drop their glyph at zero, which left two rows unaligned with the rest.)
  { id: 'daily-ops', label: 'Daily Ops', icon: 'clipboard', badge: 'interviews' },
  // The booking analytics that used to be a popup over Daily Ops, as a page.
  { id: 'bookings-analytics', label: 'Bookings Analytics', icon: 'chart' },
  // Mail Alerts opens every alert; its two submenu pages each hold one
  // category, with their own counts, filters and alert sound controls.
  { id: 'mail-notifications', label: 'Mail Alerts', icon: 'bell', badge: 'mail', subviews: [
    { id: 'mail-selection', label: 'Selection Related', icon: 'sparkles', badge: 'mail-selection' },
    { id: 'mail-interview', label: 'Interview Related', icon: 'calendar', badge: 'mail-interview' },
  ] },
  { id: 'ai-recruitment', label: 'AI Mail Review', icon: 'mail', badge: 'gmail-expired' },
  { id: 'ai-controls', label: 'AI Controls', icon: 'code' },
  { id: 'candidates', label: 'Candidates', icon: 'users', badge: 'works' },
  { id: 'data-room', label: 'Data Room', icon: 'database' },
  { id: 'attendance', label: 'Attendance', icon: 'user-check' },
  { id: 'slot-booking', label: 'Slot Booking', icon: 'calendar-plus', external: '/submit-slot', badge: 'slots' },
]

const DEFAULT_VIEW = 'daily-ops'

// Candidates is loaded when it is first needed (Phase 3). Its module and the
// payout, earnings and expenditure screens behind it were about 40% of the
// code every page downloaded and ran before showing anything, Daily Ops
// included. Their stylesheets are Candidates' own, so no other page's styles
// move. Once the opening page is idle the code is fetched anyway, so opening
// Candidates later rarely waits.
const loadCandidatesPanel = () => import('./components/CandidatesPanel.jsx')
const CandidatesPanel = React.lazy(() => loadCandidatesPanel().then(module => ({ default: module.CandidatesPanel })))
const PREFETCH_AFTER_MS = 4000

function PageLoading() {
  return <p className="business-page-loading" role="status">Loading…</p>
}

// Every page the shell can show, submenu pages included.
const ALL_VIEWS = VIEWS.flatMap(item => [item, ...(item.subviews || [])])
function viewFromLocation() {
  const requested = new URLSearchParams(window.location.hash.slice(1)).get('view')
  return ALL_VIEWS.some(item => item.id === requested && !item.external) ? requested : DEFAULT_VIEW
}

const parentOf = id => VIEWS.find(item => item.subviews?.some(sub => sub.id === id))

// Pages that lay the body out themselves rather than in the shell's padding.
const BODY_CLASS = {
  'daily-ops': ' desktop-body--daily-ops',
  'bookings-analytics': ' desktop-body--bookings-analytics',
}

/** What a badge's number counts, said in words. */
function badgeLabel(item, value) {
  return String(item.badge).startsWith('mail')
    ? `${value} unread`
    : item.badge === 'gmail-expired'
      // "2 pending" would read as work waiting rather than
      // as accounts that have stopped collecting mail.
      ? `${value} Gmail ${value === 1 ? 'account needs' : 'accounts need'} reconnecting`
      : item.badge === 'slots'
        ? `${value} confirmed upcoming slot${value === 1 ? '' : 's'}`
        : item.badge === 'works'
          ? `${value} candidate${value === 1 ? '' : 's'} need attention`
          : `${value} pending`
}

function countLabel(value) {
  return value > 99 ? '99+' : value
}

function OperationsShell({ view, onNavigate }) {
  const auth = useAuth()
  const pending = usePendingWorksContextOptional()
  const mailUnread = useMailUnreadCount()
  const mailCategoryUnread = useMailCategoryUnread()
  const [openGroups, setOpenGroups] = useState(() => new Set(['mail-notifications']))
  const gmailExpired = useGmailExpiredCount()
  const confirmedSlots = useConfirmedSlotCount()
  const [sidebarUserMenuOpen, setSidebarUserMenuOpen] = useState(false)
  const [headerUserMenuOpen, setHeaderUserMenuOpen] = useState(false)
  const [mobileNavOpen, setMobileNavOpen] = useState(false)
  const [mailStatus, setMailStatus] = useState('Offline')
  useEffect(() => subscribeMailStatus(setMailStatus), [])
  // Fetch Candidates' code once the opening page has had the network to
  // itself; a failure here is retried when the page is actually opened.
  useEffect(() => {
    const id = window.setTimeout(() => { loadCandidatesPanel().catch(() => {}) }, PREFETCH_AFTER_MS)
    return () => window.clearTimeout(id)
  }, [])
  // Changing your own password used to be reachable only through Handler Kit.
  // That page is decommissioned, so the control moved to the account menu it
  // always belonged in rather than disappearing with it.
  const [changePasswordOpen, setChangePasswordOpen] = useState(false)
  const sidebarUserMenuRef = useRef(null)
  const headerUserMenuRef = useRef(null)
  const activeView = ALL_VIEWS.find(item => item.id === view) || VIEWS[0]
  const displayName = auth.displayName || auth.username || 'Administrator'
  const userInitials = displayName.slice(0, 2).toUpperCase()
  // Phones only: the header's search and bell, the bottom bar and
  // pull-to-refresh. Nothing below is drawn at 768px and wider.
  const phone = useMediaQuery(PHONE_QUERY)
  const mobilePage = useMobilePageState()
  const [headerSearchOpen, setHeaderSearchOpen] = useState(false)
  useEffect(() => { setHeaderSearchOpen(false) }, [view])
  useEffect(() => { if (!phone) setHeaderSearchOpen(false) }, [phone])
  const { pull, refreshing, threshold } = usePullToRefresh(mobilePage.refresh, { enabled: phone && mobilePage.hasRefresh })

  useEffect(() => {
    const navigate = event => {
      const requested = event.detail?.view
      if (ALL_VIEWS.some(item => item.id === requested && !item.external)) onNavigate(requested)
    }
    window.addEventListener('teleautomation:navigate', navigate)
    return () => window.removeEventListener('teleautomation:navigate', navigate)
  }, [onNavigate])

  useEffect(() => {
    if (!sidebarUserMenuOpen && !headerUserMenuOpen) return undefined
    const close = event => {
      if (sidebarUserMenuRef.current && !sidebarUserMenuRef.current.contains(event.target)) {
        setSidebarUserMenuOpen(false)
      }
      if (headerUserMenuRef.current && !headerUserMenuRef.current.contains(event.target)) {
        setHeaderUserMenuOpen(false)
      }
    }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [sidebarUserMenuOpen, headerUserMenuOpen])

  const badgeFor = item => (item.badge === 'works'
    // candidateCount, not count: the badge sits beside Candidates, so
    // it counts candidates needing attention rather than the tasks
    // between them. One candidate missing two things is one badge.
    ? pending?.candidateCount || 0
    : item.badge === 'interviews'
      ? pending?.pendingInterviewCount || 0
      : item.badge === 'mail'
        ? mailUnread
        : item.badge === 'mail-selection'
          ? mailCategoryUnread.selection
          : item.badge === 'mail-interview'
            ? mailCategoryUnread.interview
            : item.badge === 'gmail-expired'
              ? gmailExpired
              : item.badge === 'slots'
                ? confirmedSlots
                : 0)

  const navigate = id => {
    const target = ALL_VIEWS.find(item => item.id === id)
    if (target?.external) {
      window.open(target.external, '_blank', 'noopener,noreferrer')
      setMobileNavOpen(false)
      return
    }
    onNavigate(id)
    const parent = parentOf(id)
    if (parent) setOpenGroups(groups => new Set(groups).add(parent.id))
    setMobileNavOpen(false)
  }
  const toggleGroup = id => setOpenGroups(groups => {
    const next = new Set(groups)
    if (next.has(id)) next.delete(id)
    else next.add(id)
    return next
  })

  return (
    <div className="desktop-app business-desktop-app">
      <aside className={`desktop-sidebar desktop-sidebar--sigma${mobileNavOpen ? ' desktop-sidebar--open' : ''}`}>
        <button
          type="button"
          className="desktop-sidebar__brand"
          onClick={() => navigate('candidates')}
          // The visible name leads the spoken one (WCAG 2.5.3), so "click
          // TeleAutomation" works for a voice-control user.
          aria-label="TeleAutomation: go to Candidates"
        >
          <span className="desktop-sidebar__logo" aria-hidden><Icon name="bolt" size={16} strokeWidth={2} /></span>
          <span className="desktop-sidebar__title">TeleAutomation</span>
        </button>

        <div className="business-sidebar__label">Operations</div>
        <nav className="desktop-sidebar__nav" aria-label="Operations navigation">
          {VIEWS.map(item => {
            const link = (item, sub = false) => {
            const badgeValue = badgeFor(item)
            return (
              <button
                key={item.id}
                type="button"
                className={`desktop-sidebar__link${sub ? ' desktop-sidebar__link--sub' : ''}${view === item.id ? ' desktop-sidebar__link--active' : ''}`}
                // Which section you are in was carried by the active class
                // alone, so it existed only for people who can see the
                // highlight. aria-current says the same thing out loud.
                aria-current={view === item.id ? 'page' : undefined}
                onClick={() => navigate(item.id)}
              >
                <span className="desktop-sidebar__link-icon" aria-hidden><Icon name={item.icon} size={17} /></span>
                <span>{item.label}</span>
                {/* The badge is a bare number, which reads as "Candidates 3"
                    with nothing saying what the 3 counts. */}
                {badgeValue > 0 && (
                  <span
                    className={`desktop-sidebar__badge${String(item.badge).startsWith('mail') ? ' desktop-sidebar__badge--unread' : ''}${item.badge === 'gmail-expired' ? ' desktop-sidebar__badge--fault' : ''}`}
                    aria-label={badgeLabel(item, badgeValue)}
                  >
                    {countLabel(badgeValue)}
                  </span>
                )}
              </button>
            )
            }
            if (!item.subviews) return link(item)
            const open = openGroups.has(item.id)
            return (
              <div key={item.id} className="desktop-sidebar__group">
                <div className="desktop-sidebar__group-row">
                  {link(item)}
                  <button
                    type="button"
                    className={`desktop-sidebar__group-toggle${open ? ' desktop-sidebar__group-toggle--open' : ''}`}
                    aria-expanded={open}
                    aria-controls={`${item.id}-subnav`}
                    aria-label={`${open ? 'Hide' : 'Show'} ${item.label} pages`}
                    onClick={() => toggleGroup(item.id)}
                  >
                    <span aria-hidden>⌄</span>
                  </button>
                </div>
                {open && (
                  <div className="desktop-sidebar__subnav" id={`${item.id}-subnav`} role="group" aria-label={`${item.label} pages`}>
                    {item.subviews.map(sub => link(sub, true))}
                  </div>
                )}
              </div>
            )
          })}
        </nav>

        <div className="desktop-sidebar__footer">
          <div className="desktop-sidebar__status">
            <span className="desktop-sidebar__status-check" aria-hidden>✓</span>
            {mailStatus === 'Live' ? 'Mail updates live' : `Mail updates: ${mailStatus.toLowerCase()}`}
          </div>
          <div className="desktop-sidebar__user-wrap" ref={sidebarUserMenuRef}>
            <button
              type="button"
              className="desktop-sidebar__user"
              aria-expanded={sidebarUserMenuOpen}
              onClick={() => setSidebarUserMenuOpen(open => !open)}
            >
              <span className="desktop-sidebar__user-avatar" aria-hidden>{userInitials}</span>
              <span className="desktop-sidebar__user-text">
                <span className="desktop-sidebar__user-name">{displayName}</span>
                <span className="desktop-sidebar__user-role">{auth.role || 'Administrator'}</span>
              </span>
              <span className="desktop-sidebar__user-chev" aria-hidden>▾</span>
            </button>
            {sidebarUserMenuOpen && (
              <div className="desk-user-menu desk-user-menu--sidebar" role="menu">
                {auth.enabled ? (
                  <>
                    <button
                      type="button"
                      className="desk-user-menu__item"
                      role="menuitem"
                      onClick={() => { setSidebarUserMenuOpen(false); setChangePasswordOpen(true) }}
                    >
                      Change password
                    </button>
                    <button
                      type="button"
                      className="desk-user-menu__item desk-user-menu__item--danger"
                      role="menuitem"
                      onClick={auth.logout}
                    >
                      Sign out
                    </button>
                  </>
                ) : (
                  <p className="desk-user-menu__hint">Login is not required on this server.</p>
                )}
              </div>
            )}
          </div>
        </div>
      </aside>

      {mobileNavOpen && (
        <button
          type="button"
          className="business-nav-backdrop"
          aria-label="Close navigation"
          onClick={() => setMobileNavOpen(false)}
        />
      )}

      <div className="desktop-main">
        <header className="desktop-header desktop-header--sigma business-header">
          <button
            type="button"
            className="business-menu-button"
            aria-label="Open navigation"
            onClick={() => setMobileNavOpen(true)}
          >
            ☰
          </button>
          <div className="business-header__title-wrap">
            <p className="business-header__eyebrow">{parentOf(view)?.label || <>Operations<span className="business-header__eyebrow-more"> workspace</span></>}</p>
            <h1 className="business-header__title">{activeView.label}</h1>
          </div>
          {/* The Selection / Interview pages carry their live state beside the title. */}
          {parentOf(view)?.id === 'mail-notifications' && <span className={`mail-live business-header__live${mailStatus === 'Live' ? ' mail-live--live' : ''}`}>{mailStatus}</span>}
          <div className="desktop-header__status-center business-header__status">
            <span className="desktop-header__status-pulse" aria-hidden />
            <span className="desktop-header__status-text">{mailStatus === 'Live' ? 'Mail updates live' : `Mail updates: ${mailStatus.toLowerCase()}`}</span>
          </div>
          {/* A page's own header action (Candidates: + Add) is portalled in here. */}
          <div id="page-header-actions" className="business-header__page-actions" />
          {phone && (
            <div className="m-header-tools">
              <MobileHeaderSearch search={mobilePage.search} open={headerSearchOpen} onOpenChange={setHeaderSearchOpen} />
              <button
                type="button"
                className={`m-header-icon${view === 'mail-notifications' ? ' m-header-icon--current' : ''}`}
                aria-label={mailUnread > 0 ? `Mail Alerts, ${mailUnread} unread` : 'Mail Alerts'}
                aria-current={view === 'mail-notifications' ? 'page' : undefined}
                onClick={() => navigate('mail-notifications')}
              >
                <Icon name="bell" size={21} strokeWidth={2} />
                {mailUnread > 0 && <span className="m-header-icon__dot m-header-icon__dot--alert" aria-hidden="true" />}
              </button>
            </div>
          )}
          <div className="desktop-header__actions business-header__user-wrap" ref={headerUserMenuRef}>
            <button
              type="button"
              className="desktop-header__user"
              aria-label={`${userInitials}: open account menu`}
              aria-expanded={headerUserMenuOpen}
              onClick={() => setHeaderUserMenuOpen(open => !open)}
            >
              {userInitials}
            </button>
            {headerUserMenuOpen && (
              <div className="desk-user-menu business-header__user-menu" role="menu">
                <p className="desk-user-menu__hint">Signed in as {displayName}</p>
                {auth.enabled ? (
                  <>
                    <button
                      type="button"
                      className="desk-user-menu__item"
                      role="menuitem"
                      onClick={() => { setHeaderUserMenuOpen(false); setChangePasswordOpen(true) }}
                    >
                      Change password
                    </button>
                    <button
                      type="button"
                      className="desk-user-menu__item desk-user-menu__item--danger"
                      role="menuitem"
                      onClick={auth.logout}
                    >
                      Sign out
                    </button>
                  </>
                ) : (
                  <p className="desk-user-menu__hint">Login is not required on this server.</p>
                )}
              </div>
            )}
          </div>
        </header>

        <OperatorPreferenceScope.Provider value={auth.accountId ? `${auth.role}:${auth.accountId}` : null}>
        <main className={`desktop-body business-body${BODY_CLASS[view] || ''}`}>
          {view === 'candidates' && <Suspense fallback={<PageLoading />}><CandidatesPanel /></Suspense>}
          {view === 'daily-ops' && <DailyOpsPanel />}
          {view === 'bookings-analytics' && <BookingsAnalyticsPanel />}
          {view === 'attendance' && <AttendancePanel />}
          {view === 'ai-recruitment' && <RecruitmentMailPanel />}
          {view === 'ai-controls' && <AiControlsDashboard />}
          {view === 'mail-notifications' && <MailMonitoringNotifications />}
          {view === 'mail-selection' && <MailCategoryPage key="selection" category="selection" />}
          {view === 'mail-interview' && <MailCategoryPage key="interview" category="interview" />}
          {view === 'data-room' && <DataRoomPanel />}
        </main>
        </OperatorPreferenceScope.Provider>
      </div>

      {phone && (pull > 0 || refreshing) && (
        <div
          className={`m-ptr${refreshing ? ' m-ptr--busy' : ''}${pull >= threshold ? ' m-ptr--ready' : ''}`}
          style={{ '--m-ptr-pull': `${refreshing ? threshold : pull}px` }}
          role="status"
          aria-live="polite"
        >
          <Icon name="refresh" size={18} strokeWidth={2.2} />
          <span className="m-visually-hidden">{refreshing ? 'Refreshing' : pull >= threshold ? 'Release to refresh' : 'Pull to refresh'}</span>
        </div>
      )}

      {phone && (
        <MobileBottomNav
          items={PHONE_NAV.map(item => {
            const badge = badgeFor(item)
            // A reconnect count is a fault, not new mail: under "Emails" a red
            // number read as unread messages (11 Dec 2026), so it is drawn as
            // the warning it is, as the sidebar draws it apart from unread.
            return {
              ...item, badge, badgeLabel: badge > 0 ? badgeLabel(item, badge) : '',
              badgeTone: item.badge === 'gmail-expired' ? 'warning' : undefined,
            }
          })}
          view={view}
          onNavigate={navigate}
          onMore={() => setMobileNavOpen(true)}
          moreOpen={mobileNavOpen}
        />
      )}

      <ChangePasswordModal
        open={changePasswordOpen}
        onClose={() => setChangePasswordOpen(false)}
      />
    </div>
  )
}

export default function App() {
  const [view, setView] = useState(viewFromLocation)
  const navigate = useCallback(next => {
    if (next !== viewFromLocation()) {
      const url = new URL(window.location.href)
      url.hash = next === DEFAULT_VIEW ? '' : `view=${next}`
      window.history.pushState(null, '', url)
    }
    setView(next)
  }, [])

  useEffect(() => {
    const followLocation = () => setView(viewFromLocation())
    window.addEventListener('popstate', followLocation)
    window.addEventListener('hashchange', followLocation)
    return () => {
      window.removeEventListener('popstate', followLocation)
      window.removeEventListener('hashchange', followLocation)
    }
  }, [])

  return (
    <PendingWorksProvider mainView={view}>
      <GlobalNotificationSounds />
      <MobilePageProvider>
        <OperationsShell view={view} onNavigate={navigate} />
      </MobilePageProvider>
    </PendingWorksProvider>
  )
}
