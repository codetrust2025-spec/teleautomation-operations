import { useRequestSearch } from "../hooks/useRequestSearch.js";
import { useChoicePreference, useOperatorPreference } from "../hooks/useOperatorPreference.js";
import { FilterDisclosure } from "./ui/FilterDisclosure.jsx";
import { handleTabListKeys } from "./ui/Tabs.jsx";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { API } from "../config.js";
import { subscribeMailEvents, subscribeMailStatus, traceMailAlert } from "../notifications/mailEventStream.js";
import { MOUNTED, fetchMailSummary, publishMailCategoryUnread, publishMailUnread } from "../notifications/mailUnread.js";
import { acknowledgeSelectionAlarm } from "../notifications/selectionAlarm.js";
import { SelectionAlarmControls } from "../notifications/SelectionAlarmBanner.jsx";
import { InterviewBellControls } from "../notifications/InterviewBellControls.jsx";
import { useDialogA11y } from "../hooks/useDialogA11y.js";
import { formatIstDate, formatIstDateTime, formatIstTime, formatScheduleDateTime, formatScheduleIstDateTime } from "../utils/istTime.js";
import { useConfirm } from "../context/ConfirmContext.jsx";
import { OverlayLoader } from "../Loader.jsx";
import { OriginalEmail } from "./OriginalEmail.jsx";
import { Icon } from "./ui/Icon.jsx";
import { ResetFilters, useFilterReset } from "./ui/ResetFilters.jsx";
import { useMobilePage } from "./mobile/MobilePage.jsx";

// Important candidate employment outcomes and actionable interview activity.
// NOTE: "recruitment_walkin" is intentionally absent here. Walk-in audit
// records appear in All Alerts via item.candidate_status ("Walk-in Drive")
// set by the DB. TRACKED_CLASSIFICATIONS must equal the union of
// CLASSIFICATION_GROUPS exactly — both frontend tests assert this invariant.
// Adding recruitment_walkin here without a matching group entry breaks both.
export const TRACKED_CLASSIFICATIONS = [
  "job_selection_confirmed", "offer_received",
  "hr_confirmation", "offer_accepted",
  "offer_declined", "offer_revoked", "joining_confirmed",
  "joining_date_updated", "onboarding_started", "background_verification",
  "document_verification", "compensation_confirmation",
  "interview_shortlisted", "interview_confirmed", "interview_rescheduled",
  "interview_cancelled", "interview_needs_reading",
  "post_interview_shortlisted", "final_round_cleared",
  "selection_needs_reading",
];
// Selection: selected, offer, joining and the final HR confirmation, and the
// post-selection checks that follow them. Never a shortlist or a round.
const JOB_CONFIRMED_CLASSIFICATIONS = [
  "job_selection_confirmed", "offer_received",
  "hr_confirmation", "offer_accepted",
  "offer_declined", "offer_revoked", "joining_confirmed",
  "joining_date_updated", "onboarding_started", "background_verification",
  "document_verification", "compensation_confirmation",
  // A Selection mail the reader could not read (server: selection_needs_reading).
  "selection_needs_reading",
];
// Interview: invitations, scheduling, rescheduling, assessments, rounds and
// shortlists, including a shortlist after the interviews and a cleared round.
const AUTO_BOOKING_CLASSIFICATIONS = [
  "interview_shortlisted", "interview_confirmed", "interview_rescheduled",
  // An interview mail the reader could not read is interview work too, and
  // the server groups it here (INTERVIEW_RELATED_CLASSIFICATIONS).
  "interview_cancelled", "interview_needs_reading",
  "post_interview_shortlisted", "final_round_cleared",
];

// Named rather than spelled inline so the filter option and the request
// cannot drift apart.
export const SELECTION_GROUP = "selection";
// The filter offers two groups instead of eighteen classifications. Built from
// the lists above rather than restating them, so the screen and the server
// cannot drift apart; the server derives "selection" the same way, as
// everything tracked that is not interview-related.
export const CLASSIFICATION_GROUPS = [
  { value: SELECTION_GROUP, label: "Selection Related", classifications: JOB_CONFIRMED_CLASSIFICATIONS },
  { value: "interview", label: "Interview Related", classifications: AUTO_BOOKING_CLASSIFICATIONS },
];
// What automatic booking made of an alert. The server decides which rows
// are which (`booking_result_sql`), so the list, its paging and its total
// all agree; alerts that are not booking outcomes are in neither.
export const BOOKING_RESULTS = [
  { value: "booked", label: "Successfully booked" },
  { value: "blocked", label: "Blocked" },
];
// Every filter at rest. The "All" card resets to exactly this: it used to
// rebuild the object by hand, drop the candidate and alert-type keys, and send
// both as the string "undefined" -- a candidate filter no row can match, so
// "All" emptied the table.
export const EMPTY_FILTERS = Object.freeze({
  search: "", classificationGroup: "", candidateId: "", bookingResult: "", priority: "", read: "",
});
// Above this many options a native select stops being browsable and the filter
// needs real type-ahead.
const CANDIDATE_TYPEAHEAD_THRESHOLD = 20;
const candidateLabel = (row) => row.candidate_name || row.candidate_id;
const human = (value) => String(value || "").replaceAll("_", " ").replace(/\b\w/g, (c) => c.toUpperCase());
const when = (value) => formatIstDateTime(value, {
  day: "numeric",
  hour: "numeric",
  second: undefined,
});
const confidence = (value) => `${Math.round(Number(value || 0) * 100)}%`;

// When a mail arrived, on one line as the table shows it: "8 Dec 2026, 3:21 PM".
export function receivedLabel(value) {
  const date = formatIstDate(value);
  if (date === "—") return "—";
  return `${date}, ${formatIstTime(value, { second: undefined }).toUpperCase()}`;
}

// The page numbers the pager shows, 1-based: the first, the last, and the
// current page with its neighbours; a gap of more than one page is "…".
export function pageWindow(page, pageCount) {
  if (pageCount <= 1) return [1];
  const from = Math.max(1, Math.min(page, pageCount - 2));
  const shown = new Set([1, pageCount]);
  for (let n = from; n <= Math.min(pageCount, from + 2); n += 1) shown.add(n);
  const list = [...shown].sort((x, y) => x - y);
  const out = [];
  list.forEach((n, index) => {
    const gap = index ? n - list[index - 1] : 1;
    if (gap === 2) out.push(n - 1);
    else if (gap > 2) out.push(`gap-${n}`);
    out.push(n);
  });
  return out;
}

// A status or automation label as the table shows it. The server's wording is
// kept; only its case is evened out, because 37 alerts said "Needs reading"
// beside "Interview Automatically Booked" and 50 said "AUTOMATED" beside
// "Auto Booked": every word starts with a capital, a word in capitals of four
// letters or more is written as a word, and a short acronym (BGV, HR, AI)
// stays as it is.
const SMALL_WORDS = new Set(["a", "an", "and", "as", "at", "by", "for", "in", "of", "on", "or", "the", "to", "via"]);
export function displayLabel(value) {
  return String(value || "").replaceAll("_", " ").trim().split(/\s+/).filter(Boolean)
    .map((word, index) => {
      if (/^[A-Z]{4,}$/.test(word)) return word[0] + word.slice(1).toLowerCase();
      if (/^[a-z]/.test(word) && !(index > 0 && SMALL_WORDS.has(word))) return word[0].toUpperCase() + word.slice(1);
      return word;
    })
    .join(" ");
}
/** What automatic booking did with the alert; "Automated" when it changed no booking. */
export const automationLabel = (item = {}) => displayLabel(item.booking_status || item.automation_state || "Automated");
/** The same tones as the status badge, so "Auto Booked" and "Blocked" read the same in both columns. */
export const automationTone = (item = {}) => mailStatusTone({ booking_status: automationLabel(item) });
const statusLabel = (item = {}) => displayLabel(item.candidate_status || human(item.classification));

// Which of the two filter groups an alert belongs to, for colour.
//
// Derived from CLASSIFICATION_GROUPS rather than a second list of its own, so
// the colour on a row always agrees with the filter that would select it. A
// third group added later gets a colour by adding one CSS rule, not by editing
// a mapping here that nothing would fail if you forgot.
export function mailAlertCategory(item = {}) {
  const classification = String(item?.classification || "").trim();
  if (!classification) return "";
  const group = CLASSIFICATION_GROUPS.find((entry) =>
    entry.classifications.includes(classification),
  );
  return group ? group.value : "";
}

export function mailStatusTone(item = {}) {
  const status = [item.candidate_status, item.booking_status, item.classification]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
  // A booking someone took off the roster after the mail made it: nothing is
  // wrong with the mail, but a person should see what became of the interview.
  // First, because its classification still says rescheduled or confirmed.
  if (/booking removed/.test(status)) return "warning";
  if (/automatically booked|auto booked|already booked|approved.*booked|joining confirmed|selection confirmed|selected|offer accepted|offer received/.test(status)) return "success";
  if (/final round cleared|interview confirmed|rescheduled/.test(status)) return "info";
  if (/hr confirmation|document verification|documents requested|compensation confirmation|booking blocked|blocked/.test(status)) return "warning";
  if (/processing failed|cancelled|rejected|failed/.test(status)) return "danger";
  if (/ai.retry.pending|automatic retry/.test(status)) return "warning";
  return "neutral";
}

// Why a booking was blocked, as the backend decided and explained it: a title,
// a reason and what to do, in plain words. Never reconstructed here from the
// status text or the codes -- only the backend knows which of several blocks
// applied, and how the same cause reads for an email that creates, changes or
// cancels a booking. The codes travel along for Technical details only.
const FALLBACK_TITLES = {
  interview_cancelled: "Cancellation not applied",
  interview_rescheduled: "Booking not updated",
};
export function blockingReason(item = {}) {
  if (item.booking_block?.reason) return item.booking_block;
  if (!item.booking_block_reason && !item.booking_block_reason_code) return null;
  // Without an explanation there is nothing precise to say about why, so the
  // reason stays general and whatever was stored goes to Technical details: an
  // older alert's stored sentence can be exactly the wording this panel hides.
  // A code still never becomes the reason a person reads.
  return {
    title: /assessment/i.test(item.candidate_status || "")
      ? "Assessment not booked"
      : FALLBACK_TITLES[item.classification] || "Booking not created",
    reason: "We couldn't finish this automatically.",
    action: "Please review the email and update Daily Ops if needed.",
    needs_action: true,
    technical: {
      reason_code: item.booking_block_reason_code || null,
      internal_code: item.booking_failure_code || null,
      booking_status: item.booking_status || null,
      message: item.booking_block_reason || null,
    },
  };
}

// The codes behind a block, for whoever is debugging it. Closed by default:
// nobody needs them to understand what happened or what to do.
function TechnicalDetails({ technical = {} }) {
  const rows = [
    ["Reason code", technical.reason_code, true],
    ["Internal code", technical.internal_code, true],
    ["Booking status", technical.booking_status, false],
    ["System message", technical.message, false],
  ].filter(([, value]) => value);
  if (!rows.length) return null;
  return <details className="mail-block__technical">
    <summary>Technical details</summary>
    <dl className="mail-block__codes">{rows.map(([label, value, isCode]) => <div key={label}><dt>{label}</dt><dd>{isCode ? <code>{value}</code> : value}</dd></div>)}</dl>
  </details>;
}

export async function request(path, options = {}) {
  const response = await fetch(`${API}${path}`, {
    credentials: "include",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || "Request failed");
  return body;
}

export async function downloadMailExport(params, format) {
  const response = await fetch(`${API}/api/mail-monitoring/export?${params}`, { credentials: "include" });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(error.detail || "Could not download mail alerts.");
  }
  const blob = await response.blob();
  const disposition = response.headers.get("Content-Disposition") || "";
  const match = disposition.match(/filename="?([^"]+)"?/);
  if (typeof window === "undefined" || !window.URL?.createObjectURL) return;

  const url = window.URL.createObjectURL(blob);
  const link = Object.assign(document.createElement("a"), {
    href: url,
    download: match ? match[1] : `mail_alerts.${format}`,
  });
  document.body.appendChild(link);
  try {
    link.click();
  } finally {
    link.remove();
    window.setTimeout(() => window.URL.revokeObjectURL(url), 0);
  }
}

function navigate(view, detail = {}) {
  window.dispatchEvent(new CustomEvent("teleautomation:navigate", { detail: { view, ...detail } }));
}

/**
 * Live mail events for UI.
 *
 * The socket itself now lives in notifications/mailEventStream.js and is shared
 * by every subscriber, so this page and the header bell no longer open one
 * each. Sound is not triggered here: GlobalNotificationSounds subscribes to the
 * same stream and is the only place that makes a noise, which is what stops one
 * event from being heard twice.
 */
export function useMailLive(onUpdate) {
  const [status, setStatus] = useState("Offline");
  const callback = useRef(onUpdate);
  callback.current = onUpdate;

  useEffect(() => subscribeMailEvents((payload, meta) => callback.current?.(payload, meta)), []);
  useEffect(() => subscribeMailStatus(setStatus), []);

  return status;
}

export function MailNotificationBell({ compact = false }) {
  const [open, setOpen] = useState(false);
  const [summary, setSummary] = useState({ unread: 0 });
  const [items, setItems] = useState([]);
  const [toast, setToast] = useState(null);
  const wrap = useRef(null);
  const loadVersion = useRef(0);
  const load = useCallback(async ({ since } = {}) => {
    const version = ++loadVersion.current;
    try {
      const [summaryBody, listBody] = await Promise.all([
        fetchMailSummary({ since }),
        request("/api/mail-monitoring/notifications?limit=6&offset=0"),
      ]);
      if (version !== loadVersion.current) return;
      setSummary(summaryBody.summary || {}); setItems(listBody.notifications || []);
      publishMailUnread(summaryBody.summary?.unread);
    } catch { /* API fallback will retry */ }
  }, []);
  const live = useMailLive((event, meta) => {
    if (["notification_created", "notification_updated", "important_mail_detected", "mail_retry_pending", "connected"].includes(event?.event)) load({ since: meta?.at });
    if (event?.event === "notification_created") {
      setToast(event); window.setTimeout(() => setToast(null), 6000);
    }
  });
  useEffect(() => {
    load({ since: MOUNTED }); const id = window.setInterval(() => load(), 30000); return () => window.clearInterval(id);
  }, [load]);
  useEffect(() => {
    // Ask up front so the first tracked mail doesn't spend its alert on a prompt.
    if (typeof Notification !== "undefined" && Notification.permission === "default") {
      Notification.requestPermission().catch(() => {});
    }
  }, []);
  useEffect(() => {
    const close = (event) => wrap.current && !wrap.current.contains(event.target) && setOpen(false);
    document.addEventListener("mousedown", close); return () => document.removeEventListener("mousedown", close);
  }, []);
  const action = async (id, name) => {
    await request(`/api/mail-monitoring/notifications/${id}/${name}`, { method: "POST", body: "{}" });
    await load();
  };
  const unread = Number(summary.unread || 0);
  return <div className={`mail-bell${compact ? " mail-bell--compact" : ""}`} ref={wrap}>
    <button type="button" className="mail-bell__button" aria-label={`${unread} unread mail monitoring notifications`} title="Mail monitoring alerts" onClick={() => setOpen((value) => !value)}>
      <span aria-hidden>📧</span>{unread > 0 && <span className="mail-bell__count">{unread > 99 ? "99+" : unread}</span>}
    </button>
    {open && <div className="mail-bell__popover">
      <header><div><strong>Mail monitoring</strong><span className={`mail-live mail-live--${live.toLowerCase()}`}>{live}</span></div><button type="button" onClick={() => { setOpen(false); navigate("mail-notifications"); }}>View all</button></header>
      <div className="mail-bell__list">{items.length ? items.map((item) => <article className={item.is_read ? "" : "is-unread"} key={item.id}>
        <button type="button" className="mail-bell__main" onClick={() => { if (!item.is_read) action(item.id, "read"); setOpen(false); navigate("mail-notifications", { notificationId: item.id }); }}>
          <strong>{item.candidate_name || "Candidate"} · {item.company_name || "Company pending"}</strong>
          <span>{item.candidate_status || human(item.classification)}</span><small>{when(item.email_received_at || item.created_at)}</small>
        </button>
        <button type="button" className="mail-bell__toggle" onClick={() => action(item.id, item.is_read ? "unread" : "read")}>{item.is_read ? "Unread" : "Read"}</button>
      </article>) : <p className="mail-empty">No mail alerts yet.</p>}</div>
    </div>}
    {toast && <button type="button" className="mail-alert-toast" onClick={() => { setToast(null); navigate("mail-notifications", { notificationId: toast.notification_id }); }}><strong>{toast.status || human(toast.classification)}</strong><span>{toast.candidate_name || "Candidate"}{toast.company_name ? ` · ${toast.company_name}` : ""}</span></button>}
  </div>;
}

// Three compact tabs that sit above the filter row and instantly narrow results.
// Using tab state rather than hard-coding filter values keeps the existing
// server-side filter parameters as the single source of truth: the tab merely
// pre-sets them; the advanced dropdowns still work on top.
export const MAIL_TABS = [
  { id: "unread",  label: "Unread Invitations", filterKey: "read",     filterValue: "false"         },
  { id: "retry",   label: "AI Retry Pending",   filterKey: "priority", filterValue: "retry_pending" },
  // Mail the AI read correctly whose automatic booking was refused or not
  // saved. Kept apart from AI Retry: nothing here waits on the model.
  { id: "booking", label: "Booking Failed",     filterKey: "priority", filterValue: "booking_failed" },
  { id: "all",     label: "All Alerts",          filterKey: null,       filterValue: null            },
];
// Which filter fields a tab owns. Switching tabs clears exactly these keys
// and sets the new tab's key, while leaving candidate / alert-type / search
// / booking-result untouched so users can filter within a tab.
const TAB_OWNED_KEYS = new Set(["read", "priority"]);
// The two Mail Alerts submenu pages. Each is the same screen fixed to one
// category: every request, count, export and filter on it carries the group.
export const MAIL_CATEGORY_PAGES = {
  selection: {
    title: "Selection Related",
    description: "Selected, offers, joining, final HR confirmation, BGV and onboarding.",
    unreadLabel: "Unread",
    emptyUnread: "No unread selection alerts. All caught up!",
    emptyAll: "No selection alerts yet.",
    arriving: "New selections, offers, joining and final HR confirmations appear here as soon as they arrive.",
  },
  interview: {
    title: "Interview Related",
    description: "Invitations, shortlisting, assessments, interview rounds, scheduling and rescheduling.",
    unreadLabel: "Unread",
    emptyUnread: "No unread interview alerts. All caught up!",
    emptyAll: "No interview alerts yet.",
    arriving: "New interview invitations, shortlists and schedule changes appear here as soon as they arrive.",
  },
};
// The person's filters with a tab's own key applied: exactly what that tab's
// table asks the server for.
export function filtersForTab(filters, tabId, category = "") {
  const tab = MAIL_TABS.find((t) => t.id === tabId) || MAIL_TABS[0];
  const merged = { ...filters };
  for (const key of TAB_OWNED_KEYS) merged[key] = "";
  if (tab.filterKey) merged[tab.filterKey] = tab.filterValue;
  if (category) merged.classificationGroup = category;
  return merged;
}
// The list request's filter parameters. The table and the tab counts both
// build from this, so a badge cannot count a set the table does not show.
// The list is flat: one row per mail, paged by mail, newest or oldest first.
export function filterParams(filters) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries({
    search: filters.search, classification_group: filters.classificationGroup,
    candidate_id: filters.candidateId, booking_result: filters.bookingResult,
    priority: filters.priority, is_read: filters.read,
  })) if (value !== "" && value !== undefined && value !== null) params.set(key, String(value));
  return params;
}
// The filters a person set, as opposed to a tab's own.
export const personFiltersActive = (filters) =>
  Boolean(filters.search || filters.candidateId || filters.classificationGroup || filters.bookingResult);

// Read-only. The panel reports what the pipeline decided and offers the two
// ways of acting on it that live outside this screen -- opening the booking and
// joining the meeting. It writes nothing: the correction, re-run, dismiss and
// confirm controls are retired. Legacy decision-writing endpoints return 410;
// read/unread tracking remains separate from interview state.
export function NotificationDetail({ item, onClose, actions = null }) {
  // Mounted only while open, so the dialog is open for its whole life.
  const dialogRef = useDialogA11y(true, onClose);
  const originalEmail = item.event_detail?.received_email;
  const block = blockingReason(item);
  // Empty when the invite is already IST, so the extra line appears only when
  // the reader actually has to convert something.
  const istInterviewTime = formatScheduleIstDateTime(
    item.interview_date,
    item.interview_time,
    item.interview_timezone,
  );
  return <div className="mail-detail-backdrop" role="presentation" onClick={(event) => event.target === event.currentTarget && onClose()}>
    <section ref={dialogRef} className="mail-detail" role="dialog" aria-modal="true" aria-label="Mail monitoring notification">
      <header><div><h3>{block ? block.title : (item.candidate_status || human(item.classification))}</h3><p>{item.candidate_name || "Candidate"} · {item.company_name || "Company unavailable"}</p></div><button type="button" onClick={onClose} aria-label="Close">×</button></header>
      <OriginalEmail
        email={originalEmail}
        loading={item.detail_loading}
        error={item.detail_error}
        fallbackSubject={item.email_subject}
        fallbackRecipient={item.candidate_email}
        fallbackReceivedAt={item.email_received_at}
        formatWhen={when}
      />
      {block && <section className={`mail-block${block.needs_action ? "" : " mail-block--info"}`} aria-label="Booking decision">
        <p className="mail-block__line"><span className="mail-block__label">Reason</span>{block.reason}</p>
        {block.action && <p className="mail-block__line"><span className="mail-block__label">What to do</span>{block.action}</p>}
        <TechnicalDetails technical={block.technical} />
      </section>}
      <dl><div><dt>Email</dt><dd>{item.email_subject || "No subject"}</dd></div><div><dt>From</dt><dd>{item.sender_name || item.sender_email || "Unknown"}</dd></div><div><dt>Mail received</dt><dd>{when(item.email_received_at)}</dd></div><div><dt>Tool detected</dt><dd>{when(item.created_at)}</dd></div><div><dt>AI confidence</dt><dd>{confidence(item.ai_confidence)}</dd></div><div><dt>Automation</dt><dd>{automationLabel(item)}</dd></div>{item.interview_date && <div><dt>Interview</dt><dd>{formatScheduleDateTime(item.interview_date, item.interview_time, item.interview_timezone)}</dd></div>}{istInterviewTime && <div><dt>IST Time</dt><dd>{istInterviewTime}</dd></div>}{item.interview_round && <div><dt>Round</dt><dd>{item.interview_round}</dd></div>}</dl>
      <div className="mail-detail__copy">
        <strong>Summary</strong>
        <p>{item.ai_summary || "No summary available."}</p>
        <details className="mail-detail__aside" open>
          <summary>Detection reason</summary>
          <p>{item.ai_reason || "Contextual classification"}</p>
          {/* The detector's own wording, kept for whoever is debugging; the
              line above is what a person needs. */}
          {item.ai_reason_technical && <p className="mail-detail__technical">Technical: {item.ai_reason_technical}</p>}
        </details>
        {!block && <details className="mail-detail__aside" open>
          <summary>Recommended action</summary>
          <p>{item.recommended_action || "Processed automatically; no operator decision is required."}</p>
        </details>}
      </div>
      <footer>
        {item.booking_id && <button type="button" onClick={() => { onClose(); navigate("daily-ops", { bookingId: item.booking_id, candidateId: item.candidate_id }); }}>View booking</button>}
        {/^https?:\/\//i.test(item.meeting_link || "") && <button type="button" onClick={() => window.open(item.meeting_link, "_blank", "noopener,noreferrer")}>Open meeting link</button>}
        {actions}
      </footer>
    </section>
  </div>;
}

export function MailMonitoringNotifications({ category = "" } = {}) {
  const categoryPage = MAIL_CATEGORY_PAGES[category] || null;
  const { confirm } = useConfirm();
  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [summary, setSummary] = useState({ new_offers: 0, selections: 0, joining_confirmations: 0, auto_booked_interviews: 0, ai_retry_pending: 0, unread: 0 });
  const [selected, setSelected] = useState(null);
  const [clearing, setClearing] = useState(false);
  const [downloading, setDownloading] = useState(null);
  const [emailCount, setEmailCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [page, setPage] = useOperatorPreference(`mail.${category || "all"}.page`, 0, value => Number.isSafeInteger(value) && value >= 0);
  const [pageSize, setPageSize] = useChoicePreference(`mail.${category || "all"}.page-size`, 20, [10, 20, 50]);
  const [sort, setSort] = useChoicePreference(`mail.${category || "all"}.sort`, "newest", ["newest", "oldest"]);
  const [actionError, setActionError] = useState("");
  const [filters, setFilters] = useState(EMPTY_FILTERS);
  const { query: searchQuery, pending: searchPending } = useRequestSearch(filters.search);
  const requestFilters = useMemo(() => ({ ...filters, search: searchQuery }), [filters, searchQuery]);
  // The main page opens on Unread Invitations, the actionable alerts. A
  // category page opens on All Alerts: Selection Related held 27 alerts, all
  // read, and opened on an empty Unread tab under a count of 27 (12 Nov 2026).
  const [activeTab, setActiveTab] = useChoicePreference(`mail.${category || "all"}.tab`, category ? "all" : "unread", MAIL_TABS.map(tab => tab.id));
  // Candidates that actually have alerts. Fetched once; the filter matches on
  // candidate_id, so the options have to be ids this table really holds.
  const [candidates, setCandidates] = useState([]);
  const [candidateQuery, setCandidateQuery] = useState("");
  const loadVersion = useRef(0);
  const listRequest = useRef(null);
  const pendingRenders = useRef(new Map());
  // Merge user-supplied filters with the active tab's owned filter values.
  // Tab-owned keys (read, priority) are overridden by the tab; all others
  // pass through unchanged so candidate / alert-type / search / booking-result
  // keep working inside any tab.
  const effectiveFilters = useMemo(() => filtersForTab(requestFilters, activeTab, category), [requestFilters, activeTab, category]);
  const filtersActive = personFiltersActive(category ? { ...filters, classificationGroup: "" } : filters);
  const query = useMemo(() => {
    const params = new URLSearchParams({ limit: String(pageSize), offset: String(page * pageSize), sort });
    for (const [key, value] of filterParams(effectiveFilters)) params.set(key, value);
    if (filtersActive || category) params.set("include_tab_counts", "true");
    return params.toString();
  }, [effectiveFilters, page, pageSize, sort, filtersActive, category]);
  // Search, candidate, alert type and booking result apply inside every tab,
  // so with any of them set the summary's totals are not what the tabs would
  // show: Unread said 7 above an empty table. Each tab is then counted with
  // the same request its table makes.
  // On a category page the alert type is the page's, not a filter the person set.
  // A category page always counts its own tabs: the summary's totals span both.
  const countQueries = useMemo(() => (filtersActive || category
    ? MAIL_TABS.map((tab) => {
      const params = new URLSearchParams({ limit: "1", offset: "0", sort: "newest" });
      for (const [key, value] of filterParams(filtersForTab(requestFilters, tab.id, category))) params.set(key, value);
      return [tab.id, params.toString()];
    })
    : []), [requestFilters, filtersActive, category]);
  const [filteredCounts, setFilteredCounts] = useState(null);
  const [loadError, setLoadError] = useState("");
  const [updatedAt, setUpdatedAt] = useState(null);
  const foreground = useRef(false);
  const load = useCallback(async ({ silent = false, since } = {}) => {
    if (!silent) foreground.current = true;
    const version = ++loadVersion.current;
    listRequest.current?.abort();
    if (searchPending) return;
    const controller = new AbortController();
    listRequest.current = controller;
    if (!silent) setLoading(true);
    try {
      const [list, counts] = await Promise.all([
        request(`/api/mail-monitoring/notifications?${query}`, { signal: controller.signal }),
        fetchMailSummary({ since }),
      ]);
      if (version !== loadVersion.current) return;
      let tabCounts = list.tab_counts || null;
      if (!tabCounts && countQueries.length) {
        // A frontend served during a rolling release can still use the old API.
        const totals = await Promise.all(countQueries.map(([, tabQuery]) =>
          request(`/api/mail-monitoring/notifications?${tabQuery}`, { signal: controller.signal })));
        tabCounts = Object.fromEntries(countQueries.map(([id], index) => [id, Number(totals[index]?.total || 0)]));
      }
      if (version !== loadVersion.current) return;
      if (page > 0 && page * pageSize >= (list.total || 0)) { setPage(0); return; }
      setItems(list.notifications || []);setTotal(list.total || 0);setEmailCount(list.email_count ?? list.total ?? 0);setSummary(counts.summary || {});
      setFilteredCounts(tabCounts);
      setLoadError("");
      setUpdatedAt(new Date());
      publishMailUnread(counts.summary?.unread);
      publishMailCategoryUnread(counts.summary);
    } catch (error) {
      // A failed read used to leave the table empty under "All caught up"
      // while the badge still said 7. Say it failed instead; a silent
      // refresh keeps the rows already on screen.
      if (version === loadVersion.current && foreground.current) {
        setItems([]); setTotal(0);
        setLoadError(error?.message || "Mail alerts could not be loaded.");
      }
    }
    finally { if (version === loadVersion.current) {
        foreground.current = false;
        setLoading(false);
      } }
  }, [query, countQueries, page, pageSize, setPage, searchPending]);
  const streamStatus = useMailLive((event, meta) => {
    if (["notification_created", "notification_updated"].includes(event?.event) && event?.notification_id) {
      pendingRenders.current.set(String(event.notification_id), event);
    }
    if (["notification_created","notification_updated","important_mail_detected","mail_retry_pending","connected"].includes(event?.event)) load({ silent:true, since: meta?.at });
  });
  useEffect(() => {
    // The summary is the same whatever the filters: a read already on its way
    // (the sidebar's, on opening) serves the first load and each filter change.
    load({ since: MOUNTED });
    return () => {
      loadVersion.current += 1;
      listRequest.current?.abort();
    };
  }, [load]);
  useEffect(() => {
    for (const [notificationId, event] of pendingRenders.current) {
      const visible = items.some((item) => String(item.id) === notificationId);
      traceMailAlert(visible ? "ui_row_rendered" : "ui_row_not_visible", event, { query });
      pendingRenders.current.delete(notificationId);
    }
  }, [items, query]);
  // Loaded once, not per filter change: the option list is the set of
  // candidates with alerts, which does not depend on what is filtered. A
  // failure here leaves the dropdown empty rather than blocking the table.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const data = await request("/api/mail-monitoring/candidates");
        if (!cancelled) setCandidates(data.candidates || []);
      } catch { /* filter degrades to All candidates */ }
    })();
    return () => { cancelled = true; };
  }, []);
  const set = (key) => (event) => { setPage(0); setFilters((value) => ({ ...value, [key]: event.target.value })); };
  const act = async (item, action) => { if (action !== "unread") acknowledgeSelectionAlarm(item.id); await request(`/api/mail-monitoring/notifications/${item.id}/${action}`, { method:"POST", body:"{}" }); load({ silent:true }); };
  // Switching tabs resets page only — user's candidate/alert-type/search/booking
  // filters are preserved so they keep working within the new tab view.
  const switchTab = (tabId) => { setActiveTab(tabId); setPage(0); };
  // Reset Filters (the shared button, 6 Dec 2026): search, candidate, alert
  // type, booking result and the tab back to how the page opens, on page one.
  // The alert sound and bell settings are not filters and stay.
  const filterReset = useFilterReset([
    ...["search", "candidateId", "classificationGroup", "bookingResult"].map(key => ({
      value: filters[key], initial: EMPTY_FILTERS[key],
      set: value => setFilters(current => ({ ...current, [key]: value })),
    })),
    { value: candidateQuery, initial: "", set: setCandidateQuery, isActive: () => false },
    { value: activeTab, initial: category ? "all" : "unread", set: setActiveTab },
    { value: page, initial: 0, set: setPage, pagination: true },
  ]);
  // The table scrolls inside its own box on a desktop, so another page, tab or
  // filter starts that box at the top rather than wherever the last one was.
  const wrapRef = useRef(null);
  useEffect(() => {
    const box = wrapRef.current;
    if (box && typeof box.scrollTo === "function") box.scrollTo({ top: 0 });
  }, [query]);
  const openNotification = useCallback(async (item) => {
    // Opening an alert is seeing it: its selection alarm, if any, stops.
    acknowledgeSelectionAlarm(item.id);
    setSelected({ ...item, is_read: true, detail_loading: true, detail_error: "" });
    if (!item.is_read) {
      setItems((rows) => rows.map((row) => row.id === item.id ? { ...row, is_read: true } : row));
      setSummary((value) => {
        const next = { ...value, unread: Math.max(0, Number(value.unread || 0) - 1) };
        publishMailUnread(next.unread);
        return next;
      });
      setFilteredCounts((value) => value && { ...value, unread: Math.max(0, Number(value.unread || 0) - 1) });
    }
    const detailRequest = item.ai_recruitment_event_id
      ? request(`/api/ai-recruitment/events/${item.ai_recruitment_event_id}`)
      : Promise.resolve({ event: null });
    try {
      const [detail] = await Promise.all([
        detailRequest,
        item.is_read
          ? Promise.resolve()
          : request(`/api/mail-monitoring/notifications/${item.id}/read`, { method:"POST", body:"{}" }),
      ]);
      setSelected((current) => current?.id === item.id
        ? { ...current, detail_loading: false, event_detail: detail.event || null }
        : current);
    } catch (error) {
      setSelected((current) => current?.id === item.id
        ? { ...current, detail_loading: false, detail_error: error.message || "Unable to load the original email." }
        : current);
    } finally {
      load({ silent:true });
    }
  }, [load]);
  const clearAll = async () => {
    // `total` counts candidates, so it is not a usable fallback for a dialog
    // that deletes notifications: better no number than the wrong one.
    const count=summary.visible_total ?? null;
    const confirmed = await confirm({
      title: "Clear all mail notifications?",
      message: count === null
        ? "Remove every notification from this list across every filter?"
        : `Remove all ${count} notifications from this list across every filter?`,
      confirmLabel: "Clear notifications",
      cancelLabel: "Keep notifications",
      variant: "danger",
      kept: ["Email evidence", "Booking audits", "Candidate history"],
    });
    if (!confirmed) return;
    setClearing(true);
    try {
      await request("/api/mail-monitoring/notifications/clear-all", { method:"POST", body:"{}" });
      setSelected(null);setPage(0);await load();
    } finally { setClearing(false); }
  };

  const downloadMails = async (format = "xlsx") => {
    if (downloading) return;
    setDownloading(format);
    setActionError("");
    try {
      const params = new URLSearchParams({ format });
      for (const [key, value] of Object.entries({
        search: effectiveFilters.search,
        classification_group: effectiveFilters.classificationGroup,
        candidate_id: effectiveFilters.candidateId,
        booking_result: effectiveFilters.bookingResult,
        priority: effectiveFilters.priority,
        is_read: effectiveFilters.read,
        sort,
      })) {
        if (value !== "" && value !== null && value !== undefined) params.set(key, String(value));
      }
      await downloadMailExport(params, format);
    } catch (error) {
      setActionError(error.message || "Could not download mail alerts.");
    } finally {
      setDownloading(null);
    }
  };
  // Every tab's total with no filters, from the summary endpoint.
  // On a category page, that category's totals (retry has no summary figure).
  const tabTotals = category ? {
    unread: summary[`${category}_unread`] || 0,
    retry:  0,
    booking: 0,
    all:    summary[`${category}_related`] || 0,
  } : {
    unread: summary.unread || 0,
    retry:  summary.ai_retry_pending || 0,
    booking: summary.booking_failed || 0,
    all:    summary.visible_total || 0,
  };
  // What each badge shows: what that tab's table holds under the filters set
  // now. With none set on the main page that is the summary's total.
  const tabCounts = (filtersActive || category) ? (filteredCounts || (category ? {} : tabTotals)) : tabTotals;
  const tabLabel = (tab) => (categoryPage && tab.id === "unread" ? categoryPage.unreadLabel : tab.label);
  const activeLabel = tabLabel(MAIL_TABS.find((t) => t.id === activeTab) || MAIL_TABS[0]);
  const hiddenByFilters = filtersActive ? tabTotals[activeTab] || 0 : 0;
  // The filters inside the Filter panel, for its "n active" note. The tab and
  // the search are on screen already, so they are not counted there.
  const panelFilterCount = [filters.candidateId, category ? "" : filters.classificationGroup, filters.bookingResult].filter(Boolean).length;
  const pageCount = Math.max(1, Math.ceil(total / pageSize));
  const firstShown = total ? page * pageSize + 1 : 0;
  const lastShown = Math.min(total, (page + 1) * pageSize);
  const downloadDisabled = !emailCount || downloading !== null || loading || searchPending;
  // Mark read / unread and dismiss, from the alert itself: the table keeps one
  // action, opening it. A failure is said, not swallowed.
  const actOnSelected = async (action) => {
    const item = selected;
    if (!item) return;
    setActionError("");
    try {
      await act(item, action);
      if (action === "dismiss") setSelected(null);
      else setSelected((current) => current?.id === item.id ? { ...current, is_read: action === "read" } : current);
    } catch (error) {
      setActionError(error?.message || "Could not update the alert.");
    }
  };
  // One mail per row, as the approved mockup draws it.
  const mailRow = (item) => {
    const reason = blockingReason(item);
    const company = String(item.company_name || "").trim();
    const subject = item.email_subject || "(no subject)";
    return <tr
      key={item.id}
      className={`mail-alerts__row${item.is_read ? "" : " is-unread"}`}
      tabIndex={0}
      aria-label={`Open email notification: ${item.email_subject || "no subject"}`}
      onClick={() => openNotification(item)}
      onKeyDown={(event) => {
        if (event.target !== event.currentTarget || !["Enter", " "].includes(event.key)) return;
        event.preventDefault();
        openNotification(item);
      }}
    >
      <td className="mail-alerts__cell mail-alerts__cell--candidate" title={item.candidate_email || undefined}>{item.candidate_name || item.candidate_email || "—"}</td>
      <td className="mail-alerts__cell mail-alerts__cell--company" title={[company, item.job_role].filter(Boolean).join(" · ") || undefined}>{company || "—"}</td>
      <td className="mail-alerts__cell mail-alerts__cell--status">
        <span title={statusLabel(item)} className={`mail-status mail-status--${mailStatusTone(item)}${mailAlertCategory(item) ? ` mail-status--${mailAlertCategory(item)}` : ""}`}>{statusLabel(item)}</span>
        {/* Shown in the row itself: a blocked booking is unusable information
            until you know why, and making that a click away hides it. */}
        {reason && <span className="mail-status__reason" title={reason.action ? `What to do: ${reason.action}` : undefined}>Reason: {reason.reason}</span>}
      </td>
      <td className="mail-alerts__cell mail-alerts__cell--subject" title={subject}>{subject}</td>
      <td className="mail-alerts__cell mail-alerts__cell--received" title={when(item.email_received_at)}>{receivedLabel(item.email_received_at)}</td>
      <td className="mail-alerts__cell mail-alerts__cell--confidence">{confidence(item.ai_confidence)}</td>
      <td className="mail-alerts__cell mail-alerts__cell--action" onClick={(event) => event.stopPropagation()}>
        <button type="button" className="mail-alerts__open" aria-label="Open alert" title="Open alert" onClick={() => openNotification(item)}><Icon name="eye" size={17} /></button>
      </td>
    </tr>;
  };
  // Phones (11 Dec 2026): the header's search icon and pull-to-refresh drive
  // this page's own search and Refresh.
  useMobilePage({
    search: { value: filters.search, onChange: (value) => set("search")({ target: { value } }), placeholder: "Search candidate, email, company or subject", label: "Search notifications" },
    onRefresh: () => load(),
  });
  return <section className={`mail-alerts${category ? ` mail-alerts--${category}` : ""}`}>
    {categoryPage && <p className={`mail-category-intro mail-category-intro--${category}`}>{categoryPage.description}</p>}
    <div className="mail-alerts__tabbar">
      <nav className="mail-alerts__tabs" role="tablist" onKeyDown={handleTabListKeys} aria-label={categoryPage ? `${categoryPage.title} tabs` : "Mail alerts filter tabs"}>
        {MAIL_TABS.map((tab) => {
          const count = tabCounts[tab.id] ?? 0;
          const isActive = activeTab === tab.id;
          const filteredNote = filtersActive && filteredCounts
            ? `${count} of ${tabTotals[tab.id] ?? 0} match the filters`
            : undefined;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={isActive} tabIndex={(isActive) ? 0 : -1}
              title={filteredNote}
              className={`mail-alerts__tab${isActive ? " mail-alerts__tab--active" : ""}`}
              onClick={() => switchTab(tab.id)}
            >
              <span className="mail-alerts__tab-label">{tabLabel(tab)}</span>
              <span className={`mail-alerts__count${count === 0 ? " mail-alerts__count--zero" : ""}`}>{count}</span>
            </button>
          );
        })}
      </nav>
    </div>
    <div className="mail-alerts__toolbar">
      <label className="mail-alerts__search">
        <Icon name="search" size={18} aria-hidden="true" />
        <input aria-label="Search notifications" placeholder="Search candidate, email, company or subject" value={filters.search} onChange={set("search")} />
      </label>
      <div className="mail-alerts__filter">
        <FilterDisclosure count={panelFilterCount} label="Filter">
          {/* Beyond this many options a native select is unusable, so switch to a
              datalist, which gives substring type-ahead while staying a plain
              input the existing control styling already covers. */}
          {candidates.length > CANDIDATE_TYPEAHEAD_THRESHOLD ? (
            <>
              <input
                aria-label="Candidate filter"
                list="mail-candidate-options"
                placeholder="All candidates"
                value={candidateQuery}
                onChange={(event) => {
                  const text = event.target.value;
                  setCandidateQuery(text);
                  const match = candidates.find((row) => candidateLabel(row) === text);
                  setPage(0);
                  setFilters((value) => ({ ...value, candidateId: match ? match.candidate_id : "" }));
                }}
              />
              <datalist id="mail-candidate-options">
                {candidates.map((row) => <option value={candidateLabel(row)} key={row.candidate_id} />)}
              </datalist>
            </>
          ) : (
            <select aria-label="Candidate filter" value={filters.candidateId} onChange={set("candidateId")}>
              <option value="">All candidates</option>
              {candidates.map((row) => <option value={row.candidate_id} key={row.candidate_id}>{candidateLabel(row)}</option>)}
            </select>
          )}
          {!category && <select aria-label="Alert type filter" value={filters.classificationGroup} onChange={set("classificationGroup")}>
            <option value="">All alert types</option>
            {CLASSIFICATION_GROUPS.map((group) => <option value={group.value} key={group.value}>{group.label}</option>)}
          </select>}
          <select aria-label="Booking result filter" value={filters.bookingResult} onChange={set("bookingResult")}>
            <option value="">All booking results</option>
            {BOOKING_RESULTS.map((result) => <option value={result.value} key={result.value}>{result.label}</option>)}
          </select>
          <ResetFilters filters={filterReset} className="mail-alerts__reset" />
          {/* The page's other controls, kept out of the way of the list. */}
          <div className="mail-alerts__more" role="group" aria-label="Download and alert sound">
            <div className="mail-alerts__downloads">
              <button type="button" className="mail-alerts__btn" disabled={downloadDisabled} onClick={() => downloadMails("xlsx")}><Icon name="download" size={15} aria-hidden="true" />{downloading === "xlsx" ? "Downloading…" : `Download ${emailCount} Mails`}</button>
              <button type="button" className="mail-alerts__btn" disabled={downloadDisabled} onClick={() => downloadMails("json")} aria-label="Download as JSON" title="Download as JSON">JSON</button>
            </div>
            {/* Clear all empties every category, so it stays on the main page only. */}
            {!category && <button type="button" className="mail-alerts__btn mail-alerts__btn--danger" disabled={!(summary.visible_total ?? emailCount) || clearing} onClick={clearAll}>{clearing ? "Clearing…" : "Clear all notifications"}</button>}
            {category === "interview" ? <InterviewBellControls /> : <SelectionAlarmControls showTest />}
          </div>
        </FilterDisclosure>
      </div>
      <div className="mail-alerts__toolbar-end">
        <label className="mail-alerts__sort">
          <span>Sort:</span>
          <select aria-label="Sort" value={sort} onChange={event => { setSort(event.target.value); setPage(0); }}>
            <option value="newest">Newest first</option>
            <option value="oldest">Oldest first</option>
          </select>
          <Icon name="chevron-down" size={16} aria-hidden="true" />
        </label>
        <button
          type="button"
          className="mail-alerts__refresh"
          onClick={() => load()}
          disabled={loading}
          title={updatedAt ? `Updated ${formatIstTime(updatedAt, { second: undefined })} IST · mail ${streamStatus.toLowerCase()}` : undefined}
        >Refresh<Icon name="refresh" size={17} aria-hidden="true" /></button>
      </div>
    </div>
    {actionError && <p className="mail-alerts__error" role="alert">{actionError}</p>}
    <div className="mail-alerts__panel">
      <div ref={wrapRef} className={`mail-alerts__table-wrap${loading ? " is-loading" : ""}`}>{loading && <OverlayLoader label="Loading notifications…" />}
        <table className="mail-alerts__table">
          <thead><tr>
            <th className="mail-alerts__col--candidate">Candidate</th>
            <th className="mail-alerts__col--company">Company</th>
            <th className="mail-alerts__col--status">Status</th>
            <th className="mail-alerts__col--subject">Email Subject</th>
            <th className="mail-alerts__col--received">Received (IST)</th>
            <th className="mail-alerts__col--confidence">Confidence</th>
            <th className="mail-alerts__col--action">Action</th>
          </tr></thead>
          <tbody>
            {items.map(mailRow)}
            {!loading && loadError && <tr className="mail-empty-row"><td colSpan={7} className="mail-empty">
              <div className="mail-empty-state" role="alert">
                <strong>Mail alerts could not be loaded.</strong>
                <span>{loadError}</span>
                <button type="button" className="mail-empty-state__clear" onClick={() => load()}>Retry</button>
              </div>
            </td></tr>}
            {!loading && !loadError && !items.length && <tr className="mail-empty-row"><td colSpan={7} className="mail-empty">
              <div className="mail-empty-state">
                <strong>{
                  // When advanced filters (search, candidate, alert-type, booking) are set, the
                  // generic message is always correct regardless of tab. Tab-specific friendly
                  // messages only fire when the tab itself is the sole filter applied.
                  // The filters carry across tabs, so name what they are hiding: "No
                  // unread invitations" under a badge of 7 read as a broken table.
                  filtersActive
                    ? (hiddenByFilters
                      ? `None of the ${hiddenByFilters} in ${activeLabel} match these filters.`
                      : "No notifications match these filters.")
                    : activeTab === "unread" ? (categoryPage ? categoryPage.emptyUnread : "No unread invitations. All caught up!")
                    : activeTab === "retry"  ? "No alerts are waiting for AI retry."
                    : categoryPage ? categoryPage.emptyAll
                    : "No notifications match these filters."
                }</strong>
                <span>{filtersActive
                  ? "Try another search, or reset the filters."
                  : activeTab === "retry" ? "Mails the AI could not read yet appear here until a retry succeeds."
                  : categoryPage ? categoryPage.arriving
                  : activeTab === "unread" ? "New invitations appear here as soon as they arrive."
                  : "Mail alerts appear here as they arrive."}</span>
                {filtersActive && <ResetFilters filters={filterReset} className="mail-empty-state__clear" />}
              </div>
            </td></tr>}
          </tbody>
        </table>
      </div>
      {total > 0 && <footer className="mail-alerts__pager">
        <label className="mail-alerts__rows">Rows per page:
          <select aria-label="Rows per page" value={pageSize} onChange={event => { setPageSize(Number(event.target.value)); setPage(0); }}>
            {[10, 20, 50].map(size => <option key={size} value={size}>{size}</option>)}
          </select>
          <Icon name="chevron-down" size={15} aria-hidden="true" />
        </label>
        <span className="mail-alerts__range">{firstShown}–{lastShown} of {total}</span>
        <nav className="mail-alerts__pages" aria-label="Pages">
          <button type="button" className="mail-alerts__page mail-alerts__page--prev" aria-label="Previous page" disabled={page === 0} onClick={() => setPage(value => value - 1)}><Icon name="chevron-down" size={16} aria-hidden="true" /></button>
          {pageWindow(page, pageCount).map((entry) => typeof entry === "number"
            ? <button key={entry} type="button" className={`mail-alerts__page${entry === page + 1 ? " mail-alerts__page--current" : ""}`} aria-label={`Page ${entry} of ${pageCount}`} aria-current={entry === page + 1 ? "page" : undefined} onClick={() => setPage(entry - 1)}>{entry}</button>
            : <span key={entry} className="mail-alerts__gap" aria-hidden="true">…</span>)}
          <button type="button" className="mail-alerts__page mail-alerts__page--next" aria-label="Next page" disabled={page + 1 >= pageCount} onClick={() => setPage(value => value + 1)}><Icon name="chevron-down" size={16} aria-hidden="true" /></button>
        </nav>
      </footer>}
    </div>
    {selected && <NotificationDetail item={selected} onClose={() => setSelected(null)} actions={<>
      <button type="button" onClick={() => actOnSelected(selected.is_read ? "unread" : "read")}>{selected.is_read ? "Mark as unread" : "Mark as read"}</button>
      <button type="button" onClick={() => actOnSelected("dismiss")}>Dismiss alert</button>
    </>} />}
  </section>;
}
