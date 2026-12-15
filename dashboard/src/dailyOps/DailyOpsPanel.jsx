import { OperatorPreferenceScope, useChoicePreference } from '../hooks/useOperatorPreference.js'
import { FilterDisclosure } from '../components/ui/FilterDisclosure.jsx'
import { formatIstTime } from '../utils/istTime.js'
import React, { useCallback, useContext, useEffect, useRef, useState } from 'react'
import { API } from '../config.js'
import { STATUS_TABS } from './interviewStatuses.js'
import { useAuth } from '../context/AuthContext.jsx'
import { InterviewRoster } from './InterviewRoster.jsx'
import { DEFAULT_ROSTER_SORT, ROSTER_SORT_OPTIONS, readRosterSort, rosterSortLabel, saveRosterSort } from './rosterSort.js'
import { DateCalendarPicker } from './DateCalendarPicker.jsx'
import { DailyOpsFilterMenu, toFilterList } from './DailyOpsFilterMenu.jsx'
import { appendFilterValues, sameValues } from './filterParams.js'
import { ALL_BOOKING_TYPES, ROUND_FILTER_OPTIONS, ProfileRoundFilter, channelFor } from './ProfileRoundFilter.jsx'
import { FeedbackStatusFilter } from './FeedbackStatusFilter.jsx'
import { CALENDAR_PRESETS, addDaysIso, isValidIsoDay, resolveCalendarPreset, todayIso } from './calendarDates.js'

// The calendar's quick picks, less Today: that is the button beside Filters.
const DATE_PICKER_PRESETS = CALENDAR_PRESETS.filter(preset => preset.id !== 'today')
import { Icon } from '../components/ui/Icon.jsx'
import { ResetFilters, useFilterReset } from '../components/ui/ResetFilters.jsx'
import { PHONE_QUERY, useMediaQuery } from '../utils/useMediaQuery.js'
import { MobileSheet, MobileSheetSection } from '../components/mobile/MobileSheet.jsx'
import { MobileSectionBar } from '../components/mobile/MobileSectionBar.jsx'
import { useMobilePage } from '../components/mobile/MobilePage.jsx'
import { designationFilterOptions, useDesignationTaxonomy } from '../designations/designationsApi.js'
import { primeInterviewAttendees, useInterviewAttendees } from './interviewAttendees.js'

// Phones (14 Dec 2026, owner): every status is a card in one strip that
// scrolls sideways, in the desktop order, so none of the nine is reachable only
// through Filters and sort. The sheet no longer repeats them.

/**
 * Bring a status card fully into view inside the phone strip, moving only the
 * strip: scrollIntoView would also scroll the page. Nothing happens when the
 * card already shows whole, or when the strip does not scroll (desktop and
 * tablet wrap their cards). Browsers leave a card that is focused while half
 * off the edge half visible, so keyboard focus comes through here too.
 */
export function revealStatusCard(strip, card) {
  if (!strip || !card || strip.scrollWidth <= strip.clientWidth) return
  const box = strip.getBoundingClientRect()
  const item = card.getBoundingClientRect()
  // A little room either side, so the selected border is not flush with the edge.
  const pad = 8
  let delta = 0
  if (item.left < box.left + pad) delta = item.left - box.left - pad
  else if (item.right > box.right - pad) delta = item.right - box.right + pad
  if (delta) strip.scrollLeft = Math.max(0, strip.scrollLeft + delta)
}

/** The chosen card, brought into view. */
export function revealActiveStatus(strip) {
  revealStatusCard(strip, strip?.querySelector('.ops-dash-kpi--active'))
}

/** What the phone's section bar calls the list on screen. */
function phoneListTitle({ pendingStatusView, todayActive, selectedDate, selectedPreset }) {
  if (pendingStatusView) return 'Pending status'
  if (todayActive) return "Today's interviews"
  if (selectedDate) {
    const day = new Date(`${selectedDate}T00:00:00`)
    return `Interviews on ${day.toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })}`
  }
  const preset = CALENDAR_PRESETS.find(item => item.id === selectedPreset)
  if (preset && preset.id !== 'upcoming') return `Interviews ${preset.label.toLowerCase()}`
  // The opening view: the Pending Status and Upcoming sections together.
  return 'Pending & upcoming'
}

// Desktop (11 Dec 2026): search, every filter and the actions on one row, as
// the stylesheet's own >1100px rules lay them out. Narrower screens keep them
// behind Filters and sort.
export const DESKTOP_QUERY = '(min-width: 1101px)'
// 1101-1399px the one row leaves the search box too narrow for the long
// placeholder, so it takes the phone's shorter one.
export const NARROW_DESKTOP_QUERY = '(min-width: 1101px) and (max-width: 1399px)'
/** The fields themselves, straight into the controls row. */
function InlineFilterFields({ children }) {
  return <>{children}</>
}

// The six standard rounds in interview order, then Others (round not
// specified, Assessment, any other round).
const ROUNDS = ROUND_FILTER_OPTIONS

function KpiCard({ label, value, tone = 'default', loading = false, active = false, onClick, title }) {
  return (
    <button
      type="button"
      className={`ops-dash-kpi ops-dash-kpi--${tone}${loading ? ' ops-dash-kpi--loading' : ''}${active ? ' ops-dash-kpi--active' : ''}`}
      onClick={onClick}
      aria-pressed={active}
      title={title}
    >
      <span className="ops-dash-kpi__label">{label}</span>
      <strong className="ops-dash-kpi__value">{loading ? '…' : value}</strong>
    </button>
  )
}

/**
 * What a status counter counts: each names its scope, so "Pending" reads as
 * interviews in this view with no status recorded, and nothing else.
 */
export function kpiScope(tab, scope = 'view') {
  if (scope === 'today') {
    if (tab.id === 'scheduled') return "Every interview booked for today. Click to open Today's interviews."
    if (tab.filterValue === 'pending') return "Today's interviews with no status recorded yet. Click to list them."
    return `Today's interviews marked ${tab.label}. Click to list them.`
  }
  if (tab.id === 'scheduled') return 'Every interview in the current view'
  if (tab.filterValue === 'pending') return 'Interviews in the current view with no status recorded yet'
  return `Interviews in the current view marked ${tab.label}`
}

/** "Sat 12 Dec": the day, short. */
function shortDay(iso) {
  const day = new Date(`${iso}T00:00:00`)
  return day.toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short' })
}

/**
 * What the counters count, said above them (F4, F11). The opening view's
 * list mixes every date, so its counters count today, as Bookings Analytics
 * does for the same day; every other view counts the list below it.
 */
export function kpiScopeCaption({ todayScope, pendingStatusView, todayActive, selectedDate, selectedPreset, today = todayIso() }) {
  if (todayScope || todayActive) return `Today · ${shortDay(today)}`
  if (pendingStatusView) return 'Pending Status · the list below'
  if (selectedDate) return `${shortDay(selectedDate)} · the list below`
  const preset = CALENDAR_PRESETS.find(item => item.id === selectedPreset)
  if (preset) return `${preset.label} · the list below`
  return 'Pending & upcoming · the list below'
}

const PIE_COLORS = ['#3b82f6', '#22c55e', '#f59e0b', '#a855f7', '#06b6d4', '#f43f5e', '#84cc16']
const candidateColor = (index, count) => count <= PIE_COLORS.length ? PIE_COLORS[index] : `hsl(${Math.round((index * 360) / count)} 78% 55%)`

/**
 * The bookings summary in the top bar: the donut and the count. The detail
 * behind it -- every candidate, level and technology, and the interviews --
 * is the Bookings Analytics page now, not a popup over this one (21 Oct), so
 * the button beside the donut goes there.
 */
function BookingPie({ overview = {} }) {
  const total = Number(overview.total || 0)
  const candidates = overview.by_candidate || []
  let cursor = 0
  const stops = candidates.map((item, index) => {
    const start = cursor
    cursor += total ? (Number(item.count || 0) / total) * 100 : 0
    return `${candidateColor(index, candidates.length)} ${start}% ${cursor}%`
  })
  const background = total && stops.length ? `conic-gradient(${stops.join(', ')})` : 'conic-gradient(#273244 0 100%)'
  const openAnalytics = () => window.dispatchEvent(new CustomEvent('teleautomation:navigate', { detail: { view: 'bookings-analytics' } }))

  return (
    <section className="ops-booking-pie" aria-label={`${total} interviews booked across all candidates`}>
      <div className="ops-booking-pie__chart" style={{ background }}>
        <span><strong>{total}</strong><small>booked</small></span>
      </div>
      <div className="ops-booking-pie__details">
        <strong className="ops-booking-pie__title">Bookings by candidate</strong>
        <div className="ops-booking-pie__legend">
          {candidates.map((item, index) => <span key={item.name}><i style={{ background: candidateColor(index, candidates.length) }} /><b>{item.name}</b><em>{item.count}</em></span>)}
        </div>
        <div className="ops-booking-pie__levels"><small>Levels</small>{(overview.by_level || []).map(item => <span key={item.name}><b>{item.name}</b>{item.count}</span>)}</div>
      </div>
      <button type="button" className="ops-booking-pie__open" onClick={openAnalytics} title="Open Bookings Analytics">Open Bookings Analytics</button>
    </section>
  )
}

export function DailyOpsPanel({
  loggedInSlots = [],
  activeAccount,
  accountInfo = {},
  onSelectAccount,
  onStartAll,
  startAllBusy = false,
  showFleetControls = false,
}) {
  const { attendees: attendeeOptions } = useInterviewAttendees()
  const { role, reference } = useAuth()
  // Daily Ops is shared across all authenticated operators.  Do not prefill
  // a handler's own name as an attendee filter or their roster looks empty
  // whenever another handler owns the booked slot.
  const handlerScoped = false

  // Default behavior: show all upcoming interviews automatically (including
  // today and future dates) until the user selects a date or preset.
  // After date selection: show only interviews scheduled for the selected date.
  // After preset selection: show interviews for the preset range.
  // Clearing the date or preset returns to all upcoming interviews.
  const [selectedDate, setSelectedDate] = useState('')
  // Not kept across reloads: the page always opens on Pending Status and
  // Upcoming together (11 Dec 2026), whatever period was picked last time.
  const [selectedPreset, setSelectedPreset] = useState('')
  // Each Filters field holds a list: values inside one field are
  // alternatives (Level HR or L2), different fields must all match.
  const [attendeeFilter, setAttendeeFilter] = useState([])
  const [roundFilter, setRoundFilter] = useState([])
  // Designation (taxonomy ids from features/designation_taxonomy.json), any of them.
  const [designationFilter, setDesignationFilter] = useState([])
  // The designation filter lists the master's designations, the same names
  // every page's filter offers, each with its bookings in the range.
  const { taxonomy: designationTaxonomy } = useDesignationTaxonomy()
  // Booking type (Profile + Round's Profile-wise / Round-wise): both ticked
  // means the whole roster, one ticked sends it as `channel`.
  const [bookingTypeFilter, setBookingTypeFilter] = useState(ALL_BOOKING_TYPES)
  const bookingChannel = channelFor(bookingTypeFilter)
  const [candidateSearch, setCandidateSearch] = useState('')
  const [candidateFilter, setCandidateFilter] = useState([])
  // The Status filter: interview feedback values (good, excellent, ...), any of them.
  const [feedbackFilter, setFeedbackFilter] = useState([])
  // What the loaded rows carry, for the Status menu's counts.
  const [feedbackCounts, setFeedbackCounts] = useState({})
  const changeFeedbackFilter = next => setFeedbackFilter(prev => (sameValues(prev, next) ? prev : next))
  // Phones (iPhone request, 16 Nov): Status is a section of Profile + Round, not a button of its own.
  const phone = useMediaQuery(PHONE_QUERY)
  const desktop = useMediaQuery(DESKTOP_QUERY)
  const narrowDesktop = useMediaQuery(NARROW_DESKTOP_QUERY)
  const FilterFields = desktop ? InlineFilterFields : FilterDisclosure
  const [statusFilter, setStatusFilter] = useChoicePreference('daily-ops.status', '', STATUS_TABS.map(tab => tab.filterValue))
  // Sort By is a view preference, kept across reloads in this browser. Reset
  // Filters leaves it alone (6 Dec: one shared reset on every page, which keeps
  // view preferences; until then Reset also put the sort back, owner 25 Nov).
  const preferenceAccount = useContext(OperatorPreferenceScope)
  const [sortOrder, setSortOrder] = useChoicePreference('daily-ops.sort', preferenceAccount ? DEFAULT_ROSTER_SORT : readRosterSort(), ROSTER_SORT_OPTIONS.map(option => option.value))
  const changeSortOrder = value => {
    setSortOrder(value)
    if (!preferenceAccount) saveRosterSort(value)
  }
  const [globalStats, setGlobalStats] = useState(null)
  const [loading, setLoading] = useState(true)
  const [updatedAt, setUpdatedAt] = useState(null)
  const [error, setError] = useState('')
  const [rosterCounts, setRosterCounts] = useState(null)
  // The tally of the roster's last finished read ('' while a read is out).
  const [settledTally, setSettledTally] = useState('')
  const onRosterCounts = useCallback((counts, meta) => {
    setRosterCounts(counts)
    setSettledTally(meta?.settled === false ? '' : JSON.stringify(counts))
  }, [])
  // How many interviews the list shows, every filter applied (owner, 14 Dec
  // 2026): the list's title counts this, not the counters' total. null while
  // the roster has no finished read to count.
  const [resultCount, setResultCount] = useState(null)
  // Today's summary, read only for the opening view's counters (F4).
  const [todayStats, setTodayStats] = useState(null)
  const [refreshNonce, setRefreshNonce] = useState(0)
  const [summaryReload, setSummaryReload] = useState(0)
  // Pending Status (11 Dec 2026): every interview whose time has passed with
  // no status recorded, whatever its date. The page opens on it and Upcoming
  // together, as two sections (owner, 11 Dec); the button narrows the page to
  // the ended ones, and a second click, Today, a date, a period or Reset
  // leaves that.
  const [pendingStatusView, setPendingStatusView] = useState(false)
  // Its count: the summary's, refreshed with it, and the roster's whenever
  // the roster has read it (each poll, and at once when a status is saved).
  const [awaitingCount, setAwaitingCount] = useState(null)

  /**
   * One calendar day becomes the filter. The table switches to that date's
   * records. Clearing it returns to all upcoming interviews.
   */
  function applyExactDate(iso) {
    if (!isValidIsoDay(iso)) return
    setPendingStatusView(false)
    setSelectedPreset('')
    setSelectedDate(iso)
  }

  function applyPreset(presetId) {
    if (presetId === 'upcoming') {
      clearDate()
      return
    }
    setPendingStatusView(false)
    setSelectedDate('')
    setSelectedPreset(presetId)
  }

  function clearDate() {
    setPendingStatusView(false)
    setSelectedDate('')
    setSelectedPreset('')
  }

  // The Today button beside Filters is the calendar's Today preset, one click
  // away. It reads as on for today's date picked off the grid too, since that
  // is the same view, and a second click goes back to Upcoming. Reset, the
  // calendar's Upcoming and any other date or period turn it off by replacing
  // the date; search, the status tabs and Filters narrow within it.
  const todayActive = !pendingStatusView && (selectedPreset === 'today' || (!selectedPreset && selectedDate === todayIso()))
  function toggleToday() {
    if (todayActive) clearDate()
    else applyPreset('today')
  }

  // Pending Status beside Today, and the same kind of switch: one click shows
  // only the ended interviews still waiting for a status, a second goes back
  // to the opening view (both sections). The two are never on together, and
  // it replaces any date.
  function togglePendingStatus() {
    const next = !pendingStatusView
    clearDate()
    setPendingStatusView(next)
  }

  // Upcoming only when neither a specific date nor a preset is selected (or when upcoming preset is selected)
  const upcomingOnly = !pendingStatusView && !selectedDate && (!selectedPreset || selectedPreset === 'upcoming')

  const globalRequest = useRef(0)
  const loadGlobal = useCallback(async () => {
    const revision = ++globalRequest.current
    setLoading(true)
    try {
      const today = todayIso()
      let range
      if (selectedPreset === 'today') {
        range = { from: today, to: today }
      } else if (selectedPreset && selectedPreset !== 'upcoming') {
        const p = resolveCalendarPreset(selectedPreset, today)
        range = p ? { from: p.from, to: p.to } : { from: today, to: addDaysIso(today, 30) }
      } else if (selectedDate) {
        range = { from: selectedDate, to: selectedDate }
      } else {
        range = { from: today, to: addDaysIso(today, 30) }
      }
      const params = new URLSearchParams({ from: range.from, to: range.to })
      appendFilterValues(params, 'attendee', attendeeFilter)
      appendFilterValues(params, 'round', roundFilter)
      appendFilterValues(params, 'designation', designationFilter)
      if (bookingChannel) params.set('channel', bookingChannel)
      // The dropdown is a selection and the search box is a search: sent as
      // one `search`, "Asha M S" also matched "Ashok Kumar" on "ash".
      appendFilterValues(params, 'candidate', candidateFilter)
      const search = candidateSearch.trim()
      if (search) params.set('search', search)
      // The opening view's counters count today under the same filters: the
      // same summary, for the same day, that Bookings Analytics reads.
      const todayParams = new URLSearchParams(params)
      todayParams.set('from', today)
      todayParams.set('to', today)
      if (pendingStatusView) params.set('pending_status', 'true')
      else if (upcomingOnly) params.set('upcoming_only', 'true')
      const readSummary = async query => {
        const res = await fetch(`${API}/candidates/interviews/global?${query}`, { credentials: 'include' })
        if (!(res.headers.get('content-type') || '').includes('application/json')) {
          throw new Error(`Global data ${res.status}`)
        }
        const data = await res.json()
        if (!res.ok || data.status !== 'ok') throw new Error(data.message || 'Failed to load global data')
        return data
      }
      // Today's is asked first, so the view's own summary is the latest read.
      const [todayData, data] = await Promise.all([
        upcomingOnly ? readSummary(todayParams) : null,
        readSummary(params),
      ])
      primeInterviewAttendees(data)
      if (revision !== globalRequest.current) return
      setGlobalStats(data)
      setTodayStats(todayData)
      if (Number.isFinite(data.awaiting_status_count)) setAwaitingCount(data.awaiting_status_count)
      setUpdatedAt(new Date())
      setError('')
    } catch (err) {
      if (revision === globalRequest.current) {
        setError(err.message || 'Failed to load dashboard')
        setTodayStats(null)
      }
    } finally {
      if (revision === globalRequest.current) setLoading(false)
    }
  }, [selectedDate, selectedPreset, attendeeFilter, roundFilter, designationFilter, bookingChannel, candidateSearch, candidateFilter, upcomingOnly, pendingStatusView, summaryReload])

  // Refresh has to move the counters, and they come from the roster's rows,
  // so it reloads the roster as well as the range summary. Declared after
  // loadGlobal: naming it in a dependency array before it exists is a
  // temporal-dead-zone error at render.
  const refreshAll = useCallback(() => {
    setRefreshNonce(value => value + 1)
    // Returned so pull-to-refresh can show its spinner until the read is in.
    return loadGlobal()
  }, [loadGlobal])

  // The phone shell's header search and pull-to-refresh (11 Dec 2026): the
  // same search text and the same refresh as the box and button here.
  useMobilePage({
    search: { value: candidateSearch, onChange: setCandidateSearch, placeholder: 'Search name or phone', label: 'Candidate search' },
    onRefresh: refreshAll,
  })
  const [filterSheetOpen, setFilterSheetOpen] = useState(false)
  const closeFilterSheet = useCallback(() => setFilterSheetOpen(false), [])

  // The phone strip keeps the chosen status on screen, whoever chose it: a
  // tap, Reset back to Scheduled, or a saved choice restored on load.
  const kpiStrip = useRef(null)
  useEffect(() => {
    if (phone) revealActiveStatus(kpiStrip.current)
  }, [phone, statusFilter])

  useEffect(() => {
    loadGlobal()
    return () => { globalRequest.current += 1 }
  }, [loadGlobal])

  // Today's counters follow the roster (F4): it re-reads every 30 seconds and
  // at once on a booking event, focus or a save. When what it holds changes
  // under the same view and filters -- a booking, a status recorded in another
  // tab -- today's summary is read again. A new view or filter is loadGlobal's.
  const todayRequest = useRef(0)
  const rosterChange = useRef({ view: '', tally: '' })
  // A change between two finished reads is news; the first finished read
  // after a load or a view change is only the new baseline (it is the rows the
  // summary just read), and the Status and Feedback filters only narrow rows.
  const summaryView = JSON.stringify([selectedPreset, selectedDate, upcomingOnly, pendingStatusView, attendeeFilter, roundFilter, designationFilter, bookingChannel, candidateFilter, candidateSearch.trim(), statusFilter, feedbackFilter])
  const rosterTally = settledTally
  useEffect(() => {
    const last = rosterChange.current
    rosterChange.current = { view: summaryView, tally: rosterTally }
    if (!upcomingOnly || !rosterTally || !last.tally || last.view !== summaryView || last.tally === rosterTally) return
    const revision = ++todayRequest.current
    const global = globalRequest.current
    const today = todayIso()
    const params = new URLSearchParams({ from: today, to: today })
    appendFilterValues(params, 'attendee', attendeeFilter)
    appendFilterValues(params, 'round', roundFilter)
    appendFilterValues(params, 'designation', designationFilter)
    if (bookingChannel) params.set('channel', bookingChannel)
    appendFilterValues(params, 'candidate', candidateFilter)
    if (candidateSearch.trim()) params.set('search', candidateSearch.trim())
    fetch(`${API}/candidates/interviews/global?${params}`, { credentials: 'include' })
      .then(res => res.json().then(data => (res.ok && data.status === 'ok' ? data : null)))
      .then(data => {
        // Kept only if nothing newer has been asked for since.
        if (data && revision === todayRequest.current && global === globalRequest.current) setTodayStats(data)
      })
      .catch(() => { /* the last counts stay until the next read */ })
  }, [rosterTally, summaryView, upcomingOnly, attendeeFilter, roundFilter, designationFilter, bookingChannel, candidateFilter, candidateSearch])

  // The status tabs describe the rows on screen, so they read the roster's own
  // tally. globalStats is a summary over a whole date range and ignores the
  // status filter, which is why the Pending tab could say 8 above a table of
  // 6. Everything else here still comes from the range summary.
  const interviews = rosterCounts || globalStats?.interviews || {}
  // The opening view is the exception (F4): its list holds only interviews
  // with no status, so counters tied to it read Attended 0 all day. There
  // they count today instead, and say so. A Status menu choice narrows the
  // list in a way the summary cannot, and a status counter already chosen is
  // a filter on the list, so with either the counters stay on the list.
  // With no summary to read (the server refused it), they fall back to the list.
  const todayScope = upcomingOnly && !statusFilter && feedbackFilter.length === 0 && (Boolean(todayStats) || loading)
  const kpiCounts = todayScope ? (todayStats?.interviews || {}) : interviews
  const kpiLoading = todayScope ? loading && !todayStats : loading
  const scopeCaption = kpiScopeCaption({ todayScope, pendingStatusView, todayActive, selectedDate, selectedPreset })
  // These two lists are the whole range's vocabulary, not the day's tally, so
  // they stay on the range summary. Only the counters moved.
  const rangeInterviews = globalStats?.interviews || {}
  const candidateOptions = rangeInterviews.by_candidate || []
  /** Reset Filters (the shared one): search, date or preset, the status tab
   *  and every Filters field back to how the page opens, then a fresh read of
   *  both the counters and the table. Sort By is a view preference and stays.
   *  The badge counts fields in use, not values: Level HR + L2 is one thing to
   *  put back, and so is a picked date or preset. */
  const filterReset = useFilterReset([
    { value: candidateSearch, initial: '', set: setCandidateSearch },
    // The view: Pending Status and Upcoming together is how the page opens,
    // so Pending Status alone, Today, a date or a period is what Reset puts back.
    {
      value: pendingStatusView ? 'pending-status' : (selectedDate || selectedPreset || ''),
      initial: '',
      set: () => { setSelectedDate(''); setSelectedPreset(''); setPendingStatusView(false) },
    },
    { value: statusFilter, initial: '', set: setStatusFilter },
    { value: attendeeFilter, initial: [], set: setAttendeeFilter },
    { value: roundFilter, initial: [], set: setRoundFilter },
    { value: designationFilter, initial: [], set: setDesignationFilter },
    { value: bookingTypeFilter, initial: ALL_BOOKING_TYPES, set: setBookingTypeFilter, isActive: () => Boolean(bookingChannel) },
    { value: candidateFilter, initial: [], set: setCandidateFilter },
    { value: feedbackFilter, initial: [], set: setFeedbackFilter },
  ], {
    onReset: () => {
      setSummaryReload(value => value + 1)
      setRefreshNonce(value => value + 1)
    },
  })

  // Date, Profile + Round, Filters, Today and Pending Status: the desktop row,
  // the tablet's Filters and sort, and the phone's bottom sheet all hold these.
  const filterControls = (
    <>
      <div className="ops-roster-control ops-roster-control--date">
        {/* Today is the quick filter beside Filters, so the calendar
            does not offer it a second time; it is labelled Date. */}
        <DateCalendarPicker
          value={selectedDate}
          preset={selectedPreset}
          presets={DATE_PICKER_PRESETS}
          anyDate={pendingStatusView}
          onSelectDate={applyExactDate}
          onSelectPreset={applyPreset}
        />
      </div>

      {/* Profile + Round (owner's mockup, 15 Nov): booking type --
          Profile-wise and/or Round-wise, at least one -- and any interview
          rounds, applied on every click. Technology is no longer offered. */}
      <ProfileRoundFilter
        bookingTypes={bookingTypeFilter}
        rounds={roundFilter}
        roundOptions={ROUNDS}
        onChange={({ bookingTypes, round }) => {
          setBookingTypeFilter(prev => (sameValues(prev, bookingTypes) ? prev : bookingTypes))
          setRoundFilter(prev => (sameValues(prev, round) ? prev : round))
        }}
        status={phone ? { selected: feedbackFilter, counts: feedbackCounts, onChange: changeFeedbackFilter } : null}
      />

      {/* Status (owner's mockup, 15 Nov): the feedback the Status column
          shows, several at once, with counts; applied on every click.
          On a phone it is a section of Profile + Round instead (16 Nov). */}
      {!phone && (
        <FeedbackStatusFilter
          selected={feedbackFilter}
          counts={feedbackCounts}
          onChange={changeFeedbackFilter}
        />
      )}

      <DailyOpsFilterMenu
        candidateFilter={candidateFilter}
        attendeeFilter={attendeeFilter}
        sortOrder={sortOrder}
        candidateOptions={candidateOptions}
        attendeeOptions={attendeeOptions}
        designationFilter={designationFilter}
        designationOptions={dailyOpsDesignations(designationTaxonomy, rangeInterviews.designation_options)}
        onApply={({ candidate, attendee, sort, designation }) => {
          // A field whose values did not change keeps its list, so Apply
          // with only a new sort order does not reload from the server.
          const keep = next => prev => (sameValues(prev, next) ? prev : next)
          const candidates = toFilterList(candidate)
          setCandidateFilter(keep(candidates))
          if (candidates.length) setCandidateSearch('')
          setAttendeeFilter(keep(toFilterList(attendee)))
          setDesignationFilter(keep(toFilterList(designation)))
          if (sort) changeSortOrder(sort)
        }}
      />

      <button
        type="button"
        className={`ops-roster-today${todayActive ? ' ops-roster-today--active' : ''}`}
        onClick={toggleToday}
        aria-pressed={todayActive}
        title={todayActive ? 'Showing today only (IST). Click again for all upcoming interviews' : 'Show only interviews scheduled today (IST)'}
      >
        <Icon name="calendar" size={14} strokeWidth={2.1} />
        <span>Today</span>
      </button>

      <button
        type="button"
        className={`ops-roster-today ops-roster-today--pending${pendingStatusView ? ' ops-roster-today--active' : ''}${awaitingCount > 0 ? ' ops-roster-today--waiting' : ''}`}
        onClick={togglePendingStatus}
        aria-pressed={pendingStatusView}
        title={pendingStatusView
          ? 'Showing only the ended interviews still waiting for a status, any date. Click again to show upcoming interviews too'
          : 'Show every ended interview still waiting for a status, whatever its date'}
      >
        <Icon name="info" size={14} strokeWidth={2.1} />
        <span>
          Pending Status
          {awaitingCount !== null && <>{' '}<b className="ops-roster-today__count">({awaitingCount})</b></>}
        </span>
      </button>
    </>
  )

  const updatedLabel = updatedAt ? `Updated ${formatIstTime(updatedAt, { second: undefined })}` : ''

  return (
    <div className="daily-ops-page daily-ops-page--dashboard">

      {/* ── Compact top bar: status KPIs + bookings by technology. The page
          title lives in the shell header alone; repeating it here named the
          page twice. Candidate tasks are on Candidates (Pending Works), not
          here (20 Oct). ── */}
      <div className="ops-topbar">
        {/* One tab per status the backend stores, built from the same list the
            row dropdown uses so the two cannot disagree. Scheduled stays first
            and separate: it is the booking state every row in this roster already
            has, so it counts them all and clears the attendance filter. */}
        {/* Placed in the space above the counters, so naming the scope
            moves nothing on the page. */}
        <p className="ops-topbar__scope" id="ops-kpi-scope">{scopeCaption}</p>
        <div
          ref={kpiStrip}
          className="ops-topbar__kpis"
          role="group"
          aria-labelledby="ops-kpi-scope"
          onFocus={phone ? event => revealStatusCard(kpiStrip.current, event.target.closest('.ops-dash-kpi')) : undefined}
        >
          {STATUS_TABS.map(tab => {
            const token = tab.filterValue
            const isScheduled = tab.id === 'scheduled'
            const active = isScheduled ? statusFilter === '' : statusFilter === token
            // Today's counter opens today's list, narrowed to what it counts.
            const open = todayScope
              ? () => { applyPreset('today'); setStatusFilter(token) }
              : () => setStatusFilter(active && !isScheduled ? '' : token)
            return (
              <KpiCard
                key={tab.id || tab.value || 'pending'}
                label={tab.label}
                value={kpiCounts[tab.countKey] ?? 0}
                tone={tab.kpiTone}
                title={kpiScope(tab, todayScope ? 'today' : 'view')}
                loading={kpiLoading}
                active={active}
                onClick={open}
              />
            )
          })}
        </div>

        <div className="ops-topbar__right">
          <BookingPie overview={globalStats?.booking_overview} />
        </div>
      </div>

      {/* ── Phone (11 Dec 2026 mockup): search is the header's, and the
          controls row becomes the list's title bar -- refresh, Filters and
          sort with its count, and a ⋮ menu of the quick views. ── */}
      {phone && (
        <>
          <MobileSectionBar
            title={phoneListTitle({ pendingStatusView, todayActive, selectedDate, selectedPreset })}
            count={resultCount ?? undefined}
            updated={updatedLabel}
            onRefresh={refreshAll}
            refreshing={loading}
            onFilters={() => setFilterSheetOpen(true)}
            filterCount={filterReset.count}
            filtersOpen={filterSheetOpen}
            menu={[
              { id: 'pending', label: `Pending status${awaitingCount !== null ? ` (${awaitingCount})` : ''}`, checked: pendingStatusView, onSelect: () => { if (!pendingStatusView) togglePendingStatus() } },
              { id: 'upcoming', label: 'Pending & upcoming', checked: upcomingOnly, onSelect: clearDate },
              { id: 'today', label: "Today's interviews", checked: todayActive, onSelect: () => { if (!todayActive) applyPreset('today') } },
              { id: 'reset', label: 'Reset filters', disabled: !filterReset.active, onSelect: filterReset.reset },
            ]}
            menuLabel="Views"
          />
          <MobileSheet
            open={filterSheetOpen}
            title="Filters and sort"
            onClose={closeFilterSheet}
            className="ops-filter-sheet"
            labelledBy="ops-filter-sheet-title"
            footer={(
              <>
                <button type="button" className="m-sheet__secondary" onClick={filterReset.reset} disabled={!filterReset.active}>Reset</button>
                <button type="button" className="m-sheet__primary" onClick={closeFilterSheet}>
                  {filterReset.count > 0 ? `Apply (${filterReset.count})` : 'Apply'}
                </button>
              </>
            )}
          >
            {/* No Status section: the nine statuses are the strip above the
                list (14 Dec 2026). Reset here still clears a chosen status. */}
            <MobileSheetSection title="View, date, round and sort">
              <div className="ops-roster-controls ops-roster-controls--sheet" aria-label="Roster controls">
                <div className="ops-roster-controls__filters">{filterControls}</div>
              </div>
            </MobileSheetSection>
          </MobileSheet>
        </>
      )}

      {/* ── Controls row: Search → Date → Profile + Round → Filters → Today · Pending Status → Reset → Refresh ── */}
      {!phone && <div className="ops-roster-controls" aria-label="Roster controls">
        <div className="ops-roster-controls__filters">
          <label className="ops-roster-search">
            <span className="ops-roster-search__icon" aria-hidden="true">
              <Icon name="search" size={15} />
            </span>
            <input
              placeholder={phone || narrowDesktop ? 'Search name or phone' : 'Search candidate or phone...'}
              value={candidateSearch}
              onChange={e => setCandidateSearch(e.target.value)}
              aria-label="Candidate search"
            />
          </label>

          <FilterFields count={filterReset.count} label="Filters and sort">
            {filterControls}
          </FilterFields>

          <div className="ops-roster-controls__actions">
            <ResetFilters
              filters={filterReset}
              showCount
              iconSize={13}
              className="ops-roster-clear ops-roster-reset"
              title="Reset search, candidate, attendee, profile, round and status, and go back to Pending Status and Upcoming (Sort By stays)"
            />
            <button
              type="button"
              className="ops-roster-refresh"
              onClick={refreshAll}
              disabled={loading}
              aria-label={loading ? 'Updating' : 'Refresh'}
              title={updatedAt ? `Refresh. Updated ${formatIstTime(updatedAt, { second: undefined })} IST` : 'Refresh'}
            >
              <span aria-hidden="true"><Icon name="refresh" size={14} strokeWidth={2.1} /></span>
              <span className="ops-roster-refresh__label" aria-hidden="true">{loading ? 'Updating' : 'Refresh'}</span>
            </button>
            {updatedAt && <small className="ops-roster-updated" title="Last summary update in IST">Updated {formatIstTime(updatedAt, { second: undefined })}</small>}
          </div>
        </div>
      </div>}

      {error && <p className="admin-error ops-dash-error" role="alert">{error}</p>}

      {/* ── Table fills the rest ─────────────────────────────────────── */}
      <div className="ops-dashboard ops-dashboard--v3 ops-table-area">
        <InterviewRoster
          refreshNonce={refreshNonce}
          key={`${selectedPreset}|${selectedDate}|${upcomingOnly}|${pendingStatusView}`}
          variant="dashboard"
          dashboardFromDate={
            selectedPreset
              ? resolveCalendarPreset(selectedPreset)?.from || todayIso()
              : selectedDate || todayIso()
          }
          dashboardToDate={
            selectedPreset
              ? resolveCalendarPreset(selectedPreset)?.to || todayIso()
              : selectedDate || addDaysIso(todayIso(), 30)
          }
          dashboardAttendeeFilter={attendeeFilter}
          dashboardRoundFilter={roundFilter}
          dashboardDesignationFilter={designationFilter}
          dashboardCandidateTypeFilter={bookingChannel}
          dashboardCandidate={candidateFilter}
          dashboardCandidateSearch={candidateSearch}
          dashboardStatusFilter={statusFilter}
          dashboardFeedbackFilter={feedbackFilter}
          onFeedbackCountsChange={setFeedbackCounts}
          dashboardSortOrder={sortOrder}
          upcomingOnly={upcomingOnly}
          pendingStatusOnly={pendingStatusView}
          onAwaitingCountChange={setAwaitingCount}
          unresolvedOnly={false}
          onRosterCountsChange={onRosterCounts}
          onResultCountChange={setResultCount}
          onRosterMutate={loadGlobal}
        />
      </div>
    </div>
  )
}


/** The Daily Ops designation filter's options: the master's, with each one's bookings in the range. */
export function dailyOpsDesignations(taxonomy, present) {
  const counts = Object.fromEntries((present || []).map(item => [item.id, item.count || 0]))
  if (!taxonomy) return present || []
  return designationFilterOptions(taxonomy, counts).map(item => ({
    id: item.value,
    label: (present || []).find(p => p.id === item.value)?.label || item.label,
    count: item.count,
  }))
}
