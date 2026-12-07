import { useRequestSearch } from "../hooks/useRequestSearch.js";
import { useChoicePreference, useOperatorPreference } from "../hooks/useOperatorPreference.js";
import { FilterDisclosure } from "./ui/FilterDisclosure.jsx";
import { handleTabListKeys } from "./ui/Tabs.jsx";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { API } from "../config.js";
import { subscribeMailEvents, subscribeMailStatus, traceMailAlert } from "../notifications/mailEventStream.js";
import { fetchMailSummary, publishMailCategoryUnread, publishMailUnread } from "../notifications/mailUnread.js";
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

// A time in the table: its date over its time of day. On one line
// ("16 Oct 2026, 10:33 am") it was wider than its column and ran into the next.
// The whole of it stays the tooltip.
export function AlertTime({ value }) {
  const date = formatIstDate(value);
  if (date === "—") return <span className="mail-when">—</span>;
  return <span className="mail-when" title={when(value)}>
    <span className="mail-when__date">{date}</span>
    <span className="mail-when__time">{formatIstTime(value, { second: undefined })}</span>
  </span>;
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

  useEffect(() => subscribeMailEvents((payload) => callback.current?.(payload)), []);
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
  const load = useCallback(async () => {
    const version = ++loadVersion.current;
    try {
      const [summaryBody, listBody] = await Promise.all([
        fetchMailSummary(),
        request("/api/mail-monitoring/notifications?limit=6&offset=0"),
      ]);
      if (version !== loadVersion.current) return;
      setSummary(summaryBody.summary || {}); setItems(listBody.notifications || []);
      publishMailUnread(summaryBody.summary?.unread);
    } catch { /* API fallback will retry */ }
  }, []);
  const live = useMailLive((event) => {
    if (["notification_created", "notification_updated", "important_mail_detected", "mail_retry_pending", "connected"].includes(event?.event)) load();
    if (event?.event === "notification_created") {
      setToast(event); window.setTimeout(() => setToast(null), 6000);
    }
  });
  useEffect(() => {
    load(); const id = window.setInterval(load, 30000); return () => window.clearInterval(id);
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
// The same company however it was spaced or capitalised; the server orders
// with the same rule (NOTIFICATION_COMPANY_KEY_SQL).
export const companyKey = (item) => String(item?.company_name || "").trim().toLowerCase();
// Candidate -> Company -> Mail, in the order the server returned the rows
// (each level by its latest Mail received). Built from that order rather than
// re-sorted here, so the screen cannot disagree with paging. Nothing is merged:
// every mail stays its own row. A company that belongs to an employment
// process with others (server: `employment_process`, 7 Dec 2026) is headed by
// that process -- payroll employer, client and the mail around them as one
// job -- and the candidate's count is of processes, not company names.
// Whenever the server names a mail's process, merged or not, its key is the
// section: the company as Selection and Interview Related resolve it, with
// spelling variants ("Pvt Ltd", "Pvt. Ltd", "Private Limited-TCS") as one and
// a mail with no stored company under the company its evidence names. Keyed
// by the stored name instead, one job read as five processes here and two on
// Selection Related (live, 7 Dec 2026).
export function groupByCandidateAndCompany(items) {
  const candidates = new Map();
  for (const item of items) {
    const candidateId = item.candidate_id || item.candidate_email || item.id;
    if (!candidates.has(candidateId)) {
      candidates.set(candidateId, {
        key: String(candidateId), name: item.candidate_name || "Candidate",
        email: item.candidate_email || "", count: 0, companies: new Map(),
      });
    }
    const candidate = candidates.get(candidateId);
    const own = item.employment_process?.key ? item.employment_process : null;
    const process = own?.merged ? own : null;
    const company = own ? `process:${own.key}` : companyKey(item);
    if (!candidate.companies.has(company)) {
      candidate.companies.set(company, {
        key: `${candidate.key}::${company}`,
        name: own ? (own.name || "Company not identified") : (String(item.company_name || "").trim() || "Company not identified"),
        label: process ? process.label : "",
        // A company the mail only suggests belongs to another process: shown
        // apart and counted as unverified, never as a process of its own.
        association: process ? null : own?.association || null,
        items: [],
      });
    }
    candidate.companies.get(company).items.push(item);
    candidate.count += 1;
  }
  return [...candidates.values()].map((candidate) => ({ ...candidate, companies: [...candidate.companies.values()] }));
}
const mailsLabel = (count) => `${count} ${count === 1 ? "mail" : "mails"}`;
// "4 mails · 1 employment process · 1 unverified": the same count the
// Selection and Interview pages give (MailCategoryPage countProcesses).
const processCount = (candidate) => {
  const unverified = candidate.companies.filter((c) => c.association).length;
  const processes = candidate.companies.length - unverified;
  return `${mailsLabel(candidate.count)} · ${processes} employment ${processes === 1 ? "process" : "processes"}${unverified ? ` · ${unverified} unverified` : ""}`;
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
// The table asks for `group_by=candidate`: the page unit is the candidate, so
// a candidate's mails never straddle two pages, and the server orders them
// Candidate -> Company -> Mail by Mail received. A tab badge counts mails, so
// its request stays ungrouped.
export function filterParams(filters, { grouped = false } = {}) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries({
    search: filters.search, classification_group: filters.classificationGroup,
    candidate_id: filters.candidateId, booking_result: filters.bookingResult,
    priority: filters.priority, is_read: filters.read, group_by: grouped ? "candidate" : "",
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
      <dl><div><dt>Email</dt><dd>{item.email_subject || "No subject"}</dd></div><div><dt>From</dt><dd>{item.sender_name || item.sender_email || "Unknown"}</dd></div><div><dt>Mail received</dt><dd>{when(item.email_received_at)}</dd></div><div><dt>Tool detected</dt><dd>{when(item.created_at)}</dd></div><div><dt>AI confidence</dt><dd>{confidence(item.ai_confidence)}</dd></div>{item.interview_date && <div><dt>Interview</dt><dd>{formatScheduleDateTime(item.interview_date, item.interview_time, item.interview_timezone)}</dd></div>}{istInterviewTime && <div><dt>IST Time</dt><dd>{istInterviewTime}</dd></div>}{item.interview_round && <div><dt>Round</dt><dd>{item.interview_round}</dd></div>}</dl>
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
    for (const [key, value] of filterParams(effectiveFilters, { grouped: true })) params.set(key, value);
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
  const load = useCallback(async ({ silent = false } = {}) => {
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
        fetchMailSummary(),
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
  const streamStatus = useMailLive((event) => {
    if (["notification_created", "notification_updated"].includes(event?.event) && event?.notification_id) {
      pendingRenders.current.set(String(event.notification_id), event);
    }
    if (["notification_created","notification_updated","important_mail_detected","mail_retry_pending","connected"].includes(event?.event)) load({ silent:true });
  });
  useEffect(() => {
    load();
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
  const sections = useMemo(() => groupByCandidateAndCompany(items), [items]);
  // One mail row; the candidate and company are on the headings above it.
  const mailRow = (item) => <tr
        key={item.id}
        className={`${item.is_read ? "" : "is-unread"} mail-notification-row${mailAlertCategory(item) ? ` mail-notification-row--${mailAlertCategory(item)}` : ""}`}
        tabIndex={0}
        aria-label={`Open email notification: ${item.email_subject || "no subject"}`}
        onClick={() => openNotification(item)}
        onKeyDown={(event) => {
          if (event.target !== event.currentTarget || !["Enter", " "].includes(event.key)) return;
          event.preventDefault();
          openNotification(item);
        }}
      >{/* Every long value is cut to one line on a desktop and carries its whole
          text as a tooltip; the alert itself shows everything. */}
      <td className="mail-cell mail-cell--candidate mail-row__nested"><span className="mail-row__thread" aria-hidden="true" /></td><td className="mail-cell mail-cell--company"><span className="mail-cell__text" title={item.company_name || undefined}>{item.company_name || "—"}</span><small title={item.job_role || undefined}>{item.job_role || ""}</small></td><td className="mail-cell mail-cell--status"><span title={statusLabel(item)} className={`mail-status mail-status--${mailStatusTone(item)}${mailAlertCategory(item) ? ` mail-status--${mailAlertCategory(item)}` : ""}`}>{statusLabel(item)}</span>{(() => {
        const reason = blockingReason(item);
        if (!reason) return null;
        // Shown in the row itself: a blocked booking is unusable information
        // until you know why, and making that a click away hides it.
        return <span
          className="mail-status__reason"
          title={reason.action ? `What to do: ${reason.action}` : undefined}
        >Reason: {reason.reason}</span>;
      })()}</td><td className="mail-cell mail-cell--subject" title={item.email_subject || undefined}><span className="mail-cell__subject">{item.email_subject || "(no subject)"}</span></td><td className="mail-cell mail-cell--confidence">{confidence(item.ai_confidence)}</td><td className="mail-cell mail-cell--received"><AlertTime value={item.email_received_at} /></td><td className="mail-cell mail-cell--detected"><AlertTime value={item.created_at} /></td><td className="mail-cell mail-cell--automation"><span className={`mail-automation mail-automation--${automationTone(item)}`} title={automationLabel(item)}>{automationLabel(item)}</span></td><td className="mail-cell mail-cell--actions" onClick={(event) => event.stopPropagation()}>
        <button type="button" className="mail-action" aria-label="Open alert" title="Open alert" onClick={() => openNotification(item)}><Icon name="eye" size={15} /></button>
        <button type="button" className="mail-action" aria-label={item.is_read ? "Mark as unread" : "Mark as read"} title={item.is_read ? "Mark as unread" : "Mark as read"} onClick={() => act(item, item.is_read ? "unread" : "read")}><Icon name={item.is_read ? "mail" : "check"} size={15} /></button>
        <button type="button" className="mail-action mail-action--dismiss" aria-label="Dismiss alert" title="Dismiss alert" onClick={() => act(item, "dismiss")}><Icon name="x" size={15} /></button>
      </td></tr>;
  return <section className={`mail-monitoring-page${category ? ` mail-monitoring-page--${category}` : ""}`}>
    {categoryPage && <p className={`mail-category-intro mail-category-intro--${category}`}>{categoryPage.description}</p>}
    {/* The tabs and the page's two controls share one row: the page is named
        once, in the shell header, so the controls needed no row of their own. */}
    <div className="mail-topbar">
    <nav className="mail-tabs" role="tablist" onKeyDown={handleTabListKeys} aria-label={categoryPage ? `${categoryPage.title} tabs` : "Mail alerts filter tabs"}>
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
            className={`mail-tab${isActive ? " mail-tab--active" : ""}`}
            onClick={() => switchTab(tab.id)}
          >
            <span className="mail-tab__label">{tabLabel(tab)}</span>
            <span className={`mail-tab__count${count === 0 ? " mail-tab__count--zero" : ""}`}>{count > 99 ? "99+" : count}</span>
          </button>
        );
      })}
    </nav>
    <header className="mail-monitoring-page__head"><div className="mail-monitoring-page__actions"><div className="mail-download-group"><button type="button" className="mail-download-btn" disabled={!emailCount || downloading !== null || loading || searchPending} onClick={() => downloadMails("xlsx")}>{downloading === "xlsx" ? "Downloading…" : `Download ${emailCount} Mails`}</button><button type="button" className="mail-download-btn mail-download-btn--json" disabled={!emailCount || downloading !== null || loading || searchPending} onClick={() => downloadMails("json")} aria-label="Download as JSON" title="Download as JSON">JSON</button></div>{/* Clear all empties every category, so it stays on the main page only. */}{!category && <button type="button" className="mail-clear-all" disabled={!(summary.visible_total ?? emailCount) || clearing} onClick={clearAll}>{clearing ? "Clearing…" : "Clear all notifications"}</button>}<span role="status" aria-label="Mail connection" className={`mail-live${streamStatus === "Live" ? " mail-live--live" : ""}`}>{streamStatus}</span>{category === "interview" ? <InterviewBellControls /> : <SelectionAlarmControls showTest />}</div></header>
    </div>
    <div className="mail-filters mail-filters--compact">
      <input aria-label="Search notifications" placeholder="Search candidate, email, company or subject" value={filters.search} onChange={set("search")} />
      <label className="mail-sort">Sort{' '}
        <select value={sort} onChange={event => { setSort(event.target.value); setPage(0); }}>
          <option value="newest">Newest first</option>
          <option value="oldest">Oldest first</option>
        </select>
      </label>
      <FilterDisclosure count={filterReset.count}>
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
      <ResetFilters filters={filterReset} className="mail-reset" />
      </FilterDisclosure>
    </div>
    {actionError && <p className="mail-empty-state" role="alert">{actionError}</p>}
    <div className="ui-toolbar">
      {updatedAt && <small title="Last updated in IST">Updated {formatIstTime(updatedAt, { second: undefined })}</small>}
      <button type="button" className="ui-btn ui-btn--sm" onClick={() => load()} disabled={loading}>Refresh</button>
    </div>
    <div ref={wrapRef} className={`mail-table-wrap${loading ? " is-loading" : ""}`}>{loading && <OverlayLoader label="Loading notifications…" />}<table className="mail-table mail-table--grouped"><thead><tr><th className="mail-col mail-col--candidate">Candidate</th><th className="mail-col mail-col--company">Company</th><th className="mail-col mail-col--status">Detected status</th><th className="mail-col mail-col--subject">Email subject</th><th className="mail-col mail-col--confidence">Confidence</th><th className="mail-col mail-col--received">Mail received</th><th className="mail-col mail-col--detected">Tool detected</th><th className="mail-col mail-col--automation">Automation</th><th className="mail-col mail-col--actions">Action</th></tr></thead>
      {/* One <tbody> per candidate; inside it one heading per company, then
          that company's mails. Headings are static, not sticky, so each stays
          with its own mails. */}
      {sections.map((candidate) => <tbody key={candidate.key} className="mail-group">
      <tr className="mail-group__head"><th colSpan={9} scope="colgroup">
        <strong>{candidate.name}</strong>
        {candidate.email && <small>{candidate.email}</small>}
        <span className="mail-group__count">{processCount(candidate)}</span>
      </th></tr>
      {candidate.companies.map((company) => <React.Fragment key={company.key}>
        <tr className="mail-company__head"><th colSpan={9} scope="rowgroup">
          <span className="mail-company__name">{company.name}</span>
          {company.label && <span className="mail-company__process" title={company.label}>{company.label}</span>}
          {company.association && <span className="mail-company__unverified" title={(company.association.evidence || []).join("; ")}>
            Unverified association · {company.association.name || "another process"}</span>}
          <span className="mail-company__count">{mailsLabel(company.items.length)}</span>
        </th></tr>
        {company.items.map(mailRow)}
      </React.Fragment>)}
      </tbody>)}
      {!loading && loadError && <tbody><tr className="mail-empty-row"><td colSpan={9} className="mail-empty">
        <div className="mail-empty-state" role="alert">
          <strong>Mail alerts could not be loaded.</strong>
          <span>{loadError}</span>
          <button type="button" className="mail-empty-state__clear" onClick={() => load()}>Retry</button>
        </div>
      </td></tr></tbody>}
      {!loading && !loadError && !items.length && <tbody><tr className="mail-empty-row"><td colSpan={9} className="mail-empty">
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
      </td></tr></tbody>}
    </table></div>
    {total > 0 && <footer className="mail-pagination">
      <span>{total} candidates · {mailsLabel(emailCount)}</span>
      <label>Candidates per page{' '}
        <select value={pageSize} onChange={event => { setPageSize(Number(event.target.value)); setPage(0); }}>
          {[10, 20, 50].map(size => <option key={size} value={size}>{size}</option>)}
        </select>
      </label>
      {total > pageSize && <>
        <button disabled={page === 0} onClick={() => setPage(value => value - 1)}>Previous</button>
        <span aria-label={`Page ${page + 1} of ${Math.ceil(total / pageSize)}`}>Page {page + 1}</span>
        <button disabled={(page + 1) * pageSize >= total} onClick={() => setPage(value => value + 1)}>Next</button>
      </>}
    </footer>}
    {selected && <NotificationDetail item={selected} onClose={() => setSelected(null)} />}
  </section>;
}
