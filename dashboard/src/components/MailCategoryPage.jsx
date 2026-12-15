import { useRequestSearch } from "../hooks/useRequestSearch.js";
import { FilterDisclosure } from "./ui/FilterDisclosure.jsx";
import { OperatorPreferenceScope, useChoicePreference } from "../hooks/useOperatorPreference.js";
import { useContext } from "react";
import { handleTabListKeys } from "./ui/Tabs.jsx";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { API } from "../config.js";
import {
  acknowledgeSelectionAlarm, getSelectionAlarmState, setSelectionAlarmMuted, setSelectionAlarmVolumeLevel,
  stopSelectionAlarmTest, subscribeSelectionAlarm, testSelectionAlarm,
} from "../notifications/selectionAlarm.js";
import { isInterviewBellMuted, setInterviewBellMuted, subscribeInterviewBell, testInterviewBell } from "../notifications/interviewBell.js";
import { unlockNotificationSound } from "../utils/notificationSound.js";
import { MOUNTED, fetchMailSummary, publishMailCategoryUnread, publishMailUnread } from "../notifications/mailUnread.js";
import { OverlayLoader } from "../Loader.jsx";
import { formatIstDateTime, formatIstTime } from "../utils/istTime.js";
import { OriginalEmail } from "./OriginalEmail.jsx";
import { PHONE_QUERY, useMediaQuery } from "../utils/useMediaQuery.js";
import { ResetFilters, useFilterReset } from "./ui/ResetFilters.jsx";
import { ContactActions } from "./ui/ContactActions.jsx";
import "./MailCategoryPage.css";
import {
  CLASSIFICATION_GROUPS, MAIL_CATEGORY_PAGES, displayLabel, mailAlertCategory,
  downloadMailExport, mailStatusTone, request, useMailLive,
} from "./MailMonitoringNotifications.jsx";
import { useMobilePage } from './mobile/MobilePage.jsx'
import { MobileSectionBar } from './mobile/MobileSectionBar.jsx'
import { MobileSheet, MobileSheetSection } from './mobile/MobileSheet.jsx'

/**
 * Selection Related and Interview Related, as the approved mockups draw them:
 * one compact row of counters that are the tabs (Unread, Opened, AI Retry, All
 * Alerts), one row of search, company and status filters, a Download menu and
 * the page's alert sound controls, then the cards. Interview Related shows one
 * card per email (`/api/mail-monitoring/emails`). Selection Related shows one card per Candidate + Company. A
 * card shows that group's mail count, unread and opened, and its latest
 * evidence-checked status; expanded, it lists
 * every mail of the group newest first -- Selection and Interview alike, each
 * labelled -- unread ones in blue, read ones muted. Opening a mail marks that
 * one mail read and nothing else.
 *
 * Counts and rows come from the server (`/api/mail-monitoring/groups`), so the
 * page shows production data, never mockup numbers.
 */

const PAGE_SIZE = 20;
// Interview Related lists one compact row per email, so it can show more per
// page; the reader picks 10 or 20 and the choice is kept on this device only.
// 10 is the default (owner, 12 Nov 2026). Selection keeps its fixed page of groups.
export const INTERVIEW_PAGE_SIZES = [10, 20];
const INTERVIEW_PAGE_SIZE_KEY = "mailAlerts.interview.pageSize";
function storedInterviewPageSize() {
  try {
    const value = Number(window.localStorage.getItem(INTERVIEW_PAGE_SIZE_KEY));
    return INTERVIEW_PAGE_SIZES.includes(value) ? value : INTERVIEW_PAGE_SIZES[0];
  } catch { return INTERVIEW_PAGE_SIZES[0]; }
}
function storeInterviewPageSize(value) {
  try { window.localStorage.setItem(INTERVIEW_PAGE_SIZE_KEY, String(value)); } catch { /* private mode: the choice lasts this visit */ }
}
// Selection Related can also list every alert mail on its own, newest first,
// whatever candidate or company it belongs to (owner, 29 Nov 2026). The choice
// is kept on this device; All Mails is the default (owner, same day).
export const SELECTION_VIEWS = [
  { id: "mails", label: "All Mails" },
  { id: "candidates", label: "By Candidate" },
];
const SELECTION_VIEW_KEY = "mailAlerts.selection.view";
function storedSelectionView() {
  try {
    const value = window.localStorage.getItem(SELECTION_VIEW_KEY);
    return SELECTION_VIEWS.some((view) => view.id === value) ? value : SELECTION_VIEWS[0].id;
  } catch { return SELECTION_VIEWS[0].id; }
}
function storeSelectionView(value) {
  try { window.localStorage.setItem(SELECTION_VIEW_KEY, value); } catch { /* private mode: the choice lasts this visit */ }
}
// The mockup's counters, in its order. Each is a tab with its own filter.
export const CATEGORY_TILES = [
  { id: "unread", label: "Unread", icon: "mail", params: { is_read: "false" } },
  { id: "opened", label: "Opened", icon: "eye", params: { is_read: "true" } },
  { id: "retry", label: "AI Retry", icon: "sparkles", params: { priority: "retry_pending" } },
  { id: "booking", label: "Booking failed", short: "Booking", icon: "info", phoneIcon: "calendar", params: { priority: "booking_failed" } },
  { id: "all", label: "All Alerts", icon: "layers", params: {} },
];

const SVG = {
  mail: <><rect x="3.5" y="5.5" width="17" height="13" rx="2" /><path d="m4 7 8 6 8-6" /></>,
  sparkles: <><path d="M12 4.5 13.6 9l4.4 1.5-4.4 1.6L12 16.5l-1.6-4.4L6 10.5 10.4 9z" /><path d="M18.5 4v3M17 5.5h3" /></>,
  layers: <><path d="m12 4 8.5 4.5L12 13 3.5 8.5z" /><path d="m3.5 12.5 8.5 4.5 8.5-4.5" /><path d="m3.5 16.5 8.5 4.5 8.5-4.5" /></>,
  calendar: <><rect x="4" y="5.5" width="16" height="14.5" rx="2.5" /><path d="M8 3.5v4M16 3.5v4M4 10h16" /></>,
  info: <><circle cx="12" cy="12" r="8.5" /><path d="M12 11v5M12 8h.01" /></>,
  search: <><circle cx="11" cy="11" r="6.5" /><path d="m16 16 4 4" /></>,
  building: <><path d="M5 20.5V4.5h9v16M14 9.5h5v11M3.5 20.5h17" /><path d="M8 8h.01M11 8h.01M8 11.5h.01M11 11.5h.01M8 15h.01M11 15h.01" /></>,
  tag: <><path d="M3.5 12.2V4.5h7.7l9 9-7.7 7.7z" /><circle cx="8" cy="9" r="1.2" /></>,
  chevron: <path d="m6.5 9.5 5.5 5.5 5.5-5.5" />,
  eye: <><path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z" /><circle cx="12" cy="12" r="2.8" /></>,
  dots: <><circle cx="12" cy="5.5" r="1.3" /><circle cx="12" cy="12" r="1.3" /><circle cx="12" cy="18.5" r="1.3" /></>,
  check: <><circle cx="12" cy="12" r="8.5" /><path d="m8.5 12.2 2.4 2.4 4.6-4.9" /></>,
  download: <><path d="M12 4v11M7.5 10.5 12 15l4.5-4.5" /><path d="M4.5 16.5v3h15v-3" /></>,
  sheet: <><path d="M6 3.5h8l4 4v13H6z" /><path d="M14 3.5v4h4M9 12h6M9 15h6M9 18h4" /></>,
  braces: <><path d="M9 4.5c-2 0-2.5 1-2.5 3v2c0 1.5-.8 2.5-2 2.5 1.2 0 2 1 2 2.5v2c0 2 .5 3 2.5 3" /><path d="M15 4.5c2 0 2.5 1 2.5 3v2c0 1.5.8 2.5 2 2.5-1.2 0-2 1-2 2.5v2c0 2-.5 3-2.5 3" /></>,
  speaker: <><path d="M4.5 9.5h3l4.5-4v13l-4.5-4h-3z" /><path d="M15.5 9a4 4 0 0 1 0 6M18 6.5a7.5 7.5 0 0 1 0 11" /></>,
  bell: <><path d="M6.5 16.5V11a5.5 5.5 0 0 1 11 0v5.5l1.5 2h-14z" /><path d="M10 20.5a2 2 0 0 0 4 0" /></>,
  bellOff: <><path d="M6.5 16.5V11a5.5 5.5 0 0 1 9.3-4" /><path d="M17.5 11v5.5l1.5 2H8.5M10 20.5a2 2 0 0 0 4 0M4 4l16 16" /></>,
};
function Glyph({ name, size = 20 }) {
  return <svg className={`mcp-glyph mcp-glyph--${name}`} width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">{SVG[name]}</svg>;
}

const IST = "Asia/Kolkata";
const dayKey = (date) => new Intl.DateTimeFormat("en-CA", { timeZone: IST }).format(date);
/** "Today, 09:58 AM", "Yesterday, 06:20 PM", "Mon, 20 Jan, 11:15 AM" (IST). */
export function mailWhen(value, now = new Date()) {
  const date = value ? new Date(value) : null;
  if (!date || Number.isNaN(date.getTime())) return "—";
  const time = new Intl.DateTimeFormat("en-US", { timeZone: IST, hour: "2-digit", minute: "2-digit", hour12: true }).format(date);
  const today = dayKey(now);
  const yesterday = dayKey(new Date(now.getTime() - 86400000));
  const key = dayKey(date);
  if (key === today) return `Today, ${time}`;
  if (key === yesterday) return `Yesterday, ${time}`;
  const part = (options) => new Intl.DateTimeFormat("en-GB", { timeZone: IST, ...options }).format(date);
  const day = `${part({ weekday: "short" })}, ${part({ day: "numeric" })} ${part({ month: "short" })}`;
  const year = new Intl.DateTimeFormat("en-GB", { timeZone: IST, year: "numeric" }).format(date);
  const thisYear = new Intl.DateTimeFormat("en-GB", { timeZone: IST, year: "numeric" }).format(now);
  return `${day}${year === thisYear ? "" : ` ${year}`}, ${time}`;
}

const CATEGORY_NAME = { selection: "Selection", interview: "Interview" };
// The status the alert's own mail states (server: verified_status and its
// evidence). Shown as stated; a step other than the label, a rejection or
// withdrawal, or Needs Review when the mail states none.
// A mail the reader could not classify (selection_ / interview_needs_reading)
// says "Needs reading" only while nobody has opened it; once opened it says
// "Needs Review" (16 Nov 2026: a card showed "Needs reading" beside "8 opened").
// Both use the review style, never the check mark of a verified status.
export const isNeedsReading = (classification) => /_needs_reading$/.test(String(classification || ""));
export const needsReadingLabel = (unread) => (unread ? "Needs reading" : "Needs Review");
// A read-but-unclassified email is already shown as "Opened" in its row.
// Do not repeat an unrequested "Needs Review" status anywhere on Selection
// Related; keep the underlying classification for retries and auditing.
export const selectionVisibleStatus = (label, category) => (category === "selection" && /^needs review$/i.test(String(label || "").trim()) ? "" : label);
const statusText = (item) => (isNeedsReading(item.classification)
  ? needsReadingLabel(!item.is_read)
  : displayLabel(item.verified_status || item.candidate_status || item.classification));
const EVIDENCE_NOTE = {
  "different step": "The email states this step, not the detected label.",
  "not a selection": "The email states a rejection or a withdrawal, not a selection.",
  "not stated": "The email does not state this status; open it to review.",
  "needs reading": "The reader could not classify this email; open it and act on it.",
};
const evidenceOf = (item) => (isNeedsReading(item.classification) ? "needs reading" : item.status_evidence || item.latest_status_evidence || "");
function StatusPill({ label, evidence, tone }) {
  const review = evidence === "not stated" || evidence === "needs reading";
  const kind = review ? "review" : evidence === "not a selection" ? "muted" : tone;
  return <span className={`mcp-pill mcp-pill--status mcp-pill--${kind}`}
    title={EVIDENCE_NOTE[evidence] ? `Latest status. ${EVIDENCE_NOTE[evidence]}` : "Latest verified status"}>
    <Glyph name={review || evidence === "not a selection" ? "info" : "check"} size={16} />{label}
  </span>;
}
const groupKey = (group) => `${group.candidate_id}::${group.company_key || ""}`;
// The logo tile's text: the company's first word, without legal suffixes, so
// it fits whole ("Fractal", "VHS", "HCLTech"); the full name is on the card.
const LEGAL = /^(pvt|private|ltd|limited|llp|inc|co|corp|corporation|india|the)$/i;
export function logoText(company) {
  const words = String(company || "").replace(/[^A-Za-z0-9&.' -]+/g, " ").split(/[\s-]+/).filter((w) => w && !LEGAL.test(w.replace(/\./g, "")));
  return (words[0] || String(company || "?").trim()).slice(0, 12);
}
// "Open in Gmail": optional, in a new tab, on the mailbox the mail arrived in.
export function gmailUrl(gmail) {
  const id = gmail?.thread_id || gmail?.message_id;
  if (!id) return null;
  const account = gmail.account ? `?authuser=${encodeURIComponent(gmail.account)}` : "";
  return `https://mail.google.com/mail/u/${account}#all/${encodeURIComponent(id)}`;
}
const readWhen = (value) => formatIstDateTime(value, { day: "numeric", hour: "numeric", second: undefined });
const goTo = (view, detail = {}) => window.dispatchEvent(new CustomEvent("teleautomation:navigate", { detail: { view, ...detail } }));

// Employment processes (7 Dec 2026). The server groups a candidate's
// companies into one hiring process -- payroll employer, client, agency,
// background-check vendor -- from the mail's evidence (core/employment_process.py),
// and a group is then a process. `process.merged`: several companies;
// `process.association`: a company whose tie to a process no mail proves,
// shown under that process and decided in AI Mail Review.
const UNIDENTIFIED = "Company not identified";
export function joiningDay(iso) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || ""));
  if (!match) return "";
  const months = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  return `${Number(match[3])} ${months[Number(match[2]) - 1]} ${match[1]}`;
}
// The candidate's groups with each unverified association straight after the
// process it may belong to, so it reads as that process's open question.
export function withAssociations(groups) {
  const list = [...(groups || [])];
  const keys = new Set(list.map((g) => g.company_key));
  const loose = list.filter((g) => g.process?.association && keys.has(g.process.association.process_key));
  const out = [];
  for (const group of list) {
    if (loose.includes(group)) continue;
    out.push(group);
    for (const extra of loose) if (extra.process.association.process_key === group.company_key) out.push(extra);
  }
  return out;
}
// Employment processes a candidate's groups are -- unverified associations
// and conversations with no company known counted as they read: the
// associations apart, every company-less conversation as one.
export const processLabel = (count) => `${count} employment ${count === 1 ? "process" : "processes"}`;
export function countProcesses(groups) {
  const list = groups || [];
  const unverified = list.filter((g) => g.process?.association).length;
  const processes = new Set(list.filter((g) => !g.process?.association).map((g) => (g.company_name ? g.company_key : ""))).size;
  return { processes, unverified };
}

function ProcessLine({ process }) {
  const day = joiningDay(process.joining_date);
  return <span className="mcp-process" aria-label="Employment process">
    {process.members.filter((m) => m.role !== UNIDENTIFIED || m.total).map((member) => <span key={member.key} className="mcp-process__member"
      title={`${member.name || UNIDENTIFIED} — ${member.role}${member.total ? ` · ${plural(member.total, "email")}` : ""}`}>
      <em>{member.role}</em>{member.role === UNIDENTIFIED ? (member.total ? ` · ${plural(member.total, "email")}` : "") : ` ${member.name}`}
    </span>)}
    {day && <span className="mcp-process__date">Joining {day}</span>}
  </span>;
}

function ProcessEvidence({ process }) {
  const association = process.association;
  const lines = association ? association.evidence : process.evidence;
  if (!lines?.length) return null;
  return <div className={`mcp-evidence${association ? " mcp-evidence--unverified" : ""}`}>
    <strong>{association ? `Possibly part of ${association.name || "another"}'s employment process — not merged` : "Why these companies are one employment process"}</strong>
    <ul>{lines.map((line) => <li key={line}>{line}</li>)}</ul>
    {association && <button type="button" className="mcp-evidence__review" onClick={() => goTo("ai-recruitment")}>Review in AI Mail Review</button>}
  </div>;
}

// One mail, opened inside the card: its content as the sender wrote it, and
// what can be done with it. Gmail is one optional action among them.
function MailContent({ item, content, onAction }) {
  const url = gmailUrl(content?.gmail);
  return <div className="mcp-read" role="region" aria-label={`Email: ${item.email_subject || "no subject"}`}>
    <OriginalEmail
      email={content?.email}
      loading={!content || content.loading}
      error={content?.error}
      fallbackSubject={item.email_subject}
      fallbackRecipient={item.candidate_email}
      fallbackReceivedAt={item.email_received_at}
      formatWhen={readWhen}
    />
    <div className="mcp-read__actions">
      <button type="button" onClick={() => onAction(item, "unread")}>Mark as unread</button>
      <button type="button" onClick={() => onAction(item, "dismiss")}>Dismiss alert</button>
      {item.booking_id && <button type="button" onClick={() => goTo("daily-ops", { bookingId: item.booking_id, candidateId: item.candidate_id })}>View booking</button>}
      {/^https?:\/\//i.test(item.meeting_link || "") && <a href={item.meeting_link} target="_blank" rel="noopener noreferrer">Open meeting link</a>}
      {url && <a className="mcp-read__gmail" href={url} target="_blank" rel="noopener noreferrer">Open in Gmail ↗</a>}
    </div>
  </div>;
}

const logoSize = (text) => (text.length <= 5 ? "lg" : text.length <= 8 ? "md" : "sm");
const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;

function query(params) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== "" && value !== null && value !== undefined) search.set(key, String(value));
  }
  return search.toString();
}
// A card's history is asked for in the page's category (the server lists
// that category's mail only) and under the page's tab, search and status, so
// it lists exactly the mails the card counts (6 Dec 2026).
const historyQuery = (group, category, filters = {}) => query({
  ...filters, candidate_id: group.candidate_id, company_key: group.company_key || "", classification_group: category,
});

// `alone`: the candidate's only visible company (6 Dec 2026). Its counts and
// status are then the candidate's own, already on the candidate's card, so
// this card is the company's name and its emails, with no badge row.
// `conversation`: with no company known, a card is one conversation (server:
// `_conversation_key_sql`); when a candidate has several, its subject tells
// them apart.
function GroupCard({ group, category, expanded, onToggle, history, openMails, contents, onOpenMail, onAction, onMarkAllRead, nested = false, alone = false, conversation = "" }) {
  const company = group.company_name || "Company not identified";
  const needsReading = isNeedsReading(group.latest_classification);
  const tone = mailStatusTone({ candidate_status: group.latest_status, classification: group.latest_classification });
  const listId = `mcp-history-${groupKey(group).replace(/[^a-zA-Z0-9_-]/g, "-")}`;
  const name = group.candidate_name || "Candidate";
  const kind = CATEGORY_NAME[category] || "";
  // One category (6 Dec 2026): the card counts this page's kind of mail, and
  // its history lists exactly those mails -- never the other page's.
  const total = Number(group.category_total ?? group.total) || 0;
  const unread = Number(group.category_unread ?? group.unread) || 0;
  const opened = Number(group.category_read ?? group.read) || 0;
  const items = inCategory(history?.items, category);
  const status = selectionVisibleStatus(needsReading ? needsReadingLabel(unread > 0) : group.latest_status || displayLabel(group.latest_classification || ""), category);
  const logo = group.company_name ? logoText(company) : "—";
  const process = group.process || null;
  const merged = Boolean(process?.merged);
  const association = process?.association || null;
  return <article className={`mcp-group${nested ? " mcp-group--nested" : ""}${alone ? " mcp-group--alone" : ""}${expanded ? " mcp-group--open" : ""}${unread ? " mcp-group--unread" : ""}${association ? " mcp-group--unverified" : ""}`} aria-label={`${name}, ${company}`}>
    {/* Tapping anywhere on the card opens its emails here, in the app; only
        its own buttons and links do something else. */}
    <div className="mcp-group__head" onClick={(event) => { if (!event.target.closest("button, a, input, select")) onToggle(); }}>
      <div className={`mcp-logo mcp-logo--${logoSize(logo)}`} title={company} aria-hidden="true"><span>{logo}</span></div>
      <div className="mcp-group__main">
        {/* Inside a candidate's card the candidate is already named: the company leads. */}
        <strong className="mcp-group__name" title={nested ? company : name}>{nested ? company : name}</strong>
        {nested && conversation && <span className="mcp-group__meta"><span className="mcp-group__company" title={conversation}>{conversation}</span></span>}
        {merged && <ProcessLine process={process} />}
        {association && <span className="mcp-group__meta"><span className="mcp-pill mcp-pill--unverified"
          title={`Not merged: ${association.evidence.join("; ")}. It joins ${association.name || "that"}'s process only if evidence or a review confirms it.`}>
          Unverified association · {association.name || "another process"}</span></span>}
        {!nested && <span className="mcp-group__meta">
          {group.candidate_email && <ContactActions className="mcp-group__contact" email={group.candidate_email} name={name} />}
          <span className="mcp-group__company" title={company}>{company}</span>
        </span>}
      </div>
      <button type="button" className={`mcp-chevron${expanded ? " mcp-chevron--open" : ""}`} aria-expanded={expanded} aria-controls={listId}
        aria-label={`${expanded ? "Hide" : "Show"} emails for ${name} at ${company}`} onClick={() => onToggle()}>
        <Glyph name="chevron" size={22} />
      </button>
      {/* One row of badges under the name (24 Nov): the count says what it
          counts; opened is the count less unread, so it is not shown again. */}
      {!alone && <span className="mcp-group__badges">
        <span className="mcp-pill mcp-pill--count" title={`${plural(total, `${kind} email`)} with ${company} · ${opened} opened`} aria-label={plural(total, `${kind} email`)}>
          <Glyph name="mail" size={16} />{plural(total, "email")}
        </span>
        {unread > 0 && <span className="mcp-pill mcp-pill--new" title={`Unread ${kind} emails`}>{unread} unread</span>}
        {status && <StatusPill label={status} evidence={needsReading ? "needs reading" : group.latest_status_evidence} tone={tone} />}
      </span>}
    </div>
    {expanded && <div className="mcp-history-wrap">
      {(merged || association) && <ProcessEvidence process={process} />}
      {unread > 0 && <div className="mcp-history__head">
        <button type="button" className="mcp-markall" onClick={onMarkAllRead}>Mark all as read</button>
      </div>}
      <ol className="mcp-history" id={listId} aria-label="Emails, newest first">
        {history?.loading && <li className="mcp-history__note">Loading emails…</li>}
        {history?.error && <li className="mcp-history__note" role="alert">{history.error}</li>}
        {items.map((item) => {
          const itemKind = mailAlertCategory(item);
          const evidence = evidenceOf(item);
          const visibleStatus = selectionVisibleStatus(statusText(item), category);
          const open = openMails.has(item.id);
          return <li key={item.id} className={`mcp-mail ${item.is_read ? "mcp-mail--read" : "mcp-mail--unread"}${open ? " mcp-mail--open" : ""}`}>
            <span className="mcp-mail__dot" aria-hidden="true" />
            <button type="button" className="mcp-mail__row" onClick={() => onOpenMail(item)} aria-expanded={open}
              aria-label={`${item.is_read ? "Opened" : "Unread"}: ${item.email_subject || "no subject"}`}>
              <span className="mcp-mail__icon"><Glyph name="mail" size={18} /></span>
              <span className="mcp-mail__text">
                <span className="mcp-mail__subject">{item.email_subject || "(no subject)"}</span>
                {merged && item.process_role && <span className="mcp-mail__from">{item.process_role === UNIDENTIFIED ? UNIDENTIFIED : `${item.process_role} · ${item.member_name || UNIDENTIFIED}`}</span>}
                <span className={`mcp-mail__label${itemKind ? ` mcp-mail__label--${itemKind}` : ""}${visibleStatus && (evidence === "not stated" || evidence === "needs reading") ? " mcp-mail__label--review" : ""}`}
                  title={visibleStatus ? EVIDENCE_NOTE[evidence] : undefined}>{itemKind ? CATEGORY_NAME[itemKind] : ""}{visibleStatus ? `${itemKind ? " · " : ""}${visibleStatus}` : ""}</span>
              </span>
              <span className={`mcp-state mcp-state--${item.is_read ? "read" : "unread"}`}>{item.is_read ? "Opened" : "Unread"}</span>
              <span className="mcp-mail__when">{mailWhen(item.email_received_at || item.created_at)}</span>
            </button>
            {open && <MailContent item={item} content={contents[item.id]} onAction={onAction} />}
          </li>;
        })}
        {history && !history.loading && !history.error && !items.length && <li className="mcp-history__note">No emails in this group.</li>}
      </ol>
    </div>}
  </article>;
}

// Selection Related, 24 Nov: one card per candidate. The server pages by
// candidate (`group_by=candidate`) and returns every company group of each,
// newest first, so the rows only need gathering here, in the order they came.
export function groupsByCandidate(groups) {
  const byId = new Map();
  for (const group of groups || []) {
    if (!byId.has(group.candidate_id)) byId.set(group.candidate_id, { key: group.candidate_id, candidate_id: group.candidate_id, groups: [] });
    byId.get(group.candidate_id).groups.push(group);
  }
  return [...byId.values()].map((entry) => {
    const sum = (field, fallback) => entry.groups.reduce((total, g) => total + (Number(g[field] ?? g[fallback]) || 0), 0);
    // The latest status is the newest company's: groups arrive newest first.
    const latest = [...entry.groups].sort((a, b) => String(b.latest_at || "").localeCompare(String(a.latest_at || "")))[0];
    return {
      ...entry,
      name: entry.groups.find((g) => g.candidate_name)?.candidate_name || "Candidate",
      email: entry.groups.find((g) => g.candidate_email)?.candidate_email || "",
      total: sum("category_total", "total"),
      unread: sum("category_unread", "unread"),
      opened: sum("category_read", "read"),
      latest,
    };
  });
}

const initials = (name) => String(name || "").trim().split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0].toUpperCase()).join("") || "—";

// One candidate: their total alerts, how many companies, and the latest
// status; expanded, each company's card with its own emails (history, mark
// all read, opening a mail). With several visible companies each card keeps
// its own counts; with one, they would only repeat these, so it shows none.
// "Visible" is what the server returned under the page's filters and search.
function CandidateCard({ candidate, category, expanded, onToggle, children }) {
  const kind = CATEGORY_NAME[category] || "";
  const { latest } = candidate;
  const needsReading = isNeedsReading(latest?.latest_classification);
  const tone = mailStatusTone({ candidate_status: latest?.latest_status, classification: latest?.latest_classification });
  const status = latest ? selectionVisibleStatus(needsReading ? needsReadingLabel(candidate.unread > 0) : latest.latest_status || displayLabel(latest.latest_classification || ""), category) : "";
  // Distinct employment opportunities (7 Dec 2026): a payroll employer, its
  // client and the mail around them are one process; an unverified
  // association is counted apart; conversations with no company known are one.
  const { processes, unverified } = countProcesses(candidate.groups);
  const listId = `mcp-candidate-${String(candidate.key).replace(/[^a-zA-Z0-9_-]/g, "-")}`;
  return <article className={`mcp-group mcp-group--candidate${expanded ? " mcp-group--open" : ""}${candidate.unread ? " mcp-group--unread" : ""}`} aria-label={candidate.name}>
    <div className="mcp-group__head" onClick={(event) => { if (!event.target.closest("button, a, input, select")) onToggle(); }}>
      <div className="mcp-logo mcp-logo--lg mcp-logo--person" aria-hidden="true"><span>{initials(candidate.name)}</span></div>
      <div className="mcp-group__main">
        <strong className="mcp-group__name" title={candidate.name}>{candidate.name}</strong>
        {candidate.email && <span className="mcp-group__meta"><ContactActions className="mcp-group__contact" email={candidate.email} name={candidate.name} /></span>}
      </div>
      <button type="button" className={`mcp-chevron${expanded ? " mcp-chevron--open" : ""}`} aria-expanded={expanded} aria-controls={listId}
        aria-label={`${expanded ? "Hide" : "Show"} companies and emails for ${candidate.name}`} onClick={() => onToggle()}>
        <Glyph name="chevron" size={22} />
      </button>
      <span className="mcp-group__badges">
        <span className="mcp-pill mcp-pill--count" title={`${plural(candidate.total, `${kind} alert`)} in total · ${candidate.opened} opened`} aria-label={plural(candidate.total, `${kind} alert`)}>
          <Glyph name="mail" size={16} />{plural(candidate.total, "alert")}
        </span>
        <span className="mcp-pill mcp-pill--companies" title={`${processLabel(processes)}: the companies of one hiring process count once`}>
          <Glyph name="building" size={16} />{processLabel(processes)}
        </span>
        {unverified > 0 && <span className="mcp-pill mcp-pill--unverified" title="Companies whose tie to an employment process no mail proves yet: review them in AI Mail Review">
          {unverified} unverified</span>}
        {candidate.unread > 0 && <span className="mcp-pill mcp-pill--new" title={`Unread ${kind} alerts`}>{candidate.unread} unread</span>}
        {status && <StatusPill label={status} evidence={needsReading ? "needs reading" : latest?.latest_status_evidence} tone={tone} />}
      </span>
    </div>
    {expanded && <div className="mcp-candidate__companies" id={listId} role="group" aria-label={`${candidate.name}'s companies`}>{children}</div>}
  </article>;
}

// Where a company came from when the alert itself named none (server:
// core/mail_alert_company.py). Shown on hover; the name itself is plain.
const COMPANY_SOURCE = {
  booking: "from this interview's booking",
  thread: "from the same email thread",
  sender: "from the employer's own email domain",
  "forwarded sender": "from the forwarded mail's original sender",
  "job board relay": "from the recruiter's own domain behind the job board",
  "sender name": "from the sender's name",
  subject: "stated in the subject",
  "email body": "stated in the email",
  "candidate name": "the company stored for this mail was the candidate's own name",
};

// Interview Related: one card per email, no grouping. Candidate, company,
// subject, the status the mail states, when it arrived, and Unread / Opened.
// Tapping it opens the mail here and marks that one mail read.
export function EmailCard({ item, open, content, onOpenMail, onAction }) {
  const name = item.candidate_name || "Candidate";
  const company = item.company_name || "Company not identified";
  const evidence = evidenceOf(item);
  const unread = !item.is_read;
  return <article className={`mcp-email${unread ? " mcp-email--unread" : " mcp-email--read"}${open ? " mcp-email--open" : ""}`}
    aria-label={`${unread ? "Unread" : "Opened"}: ${name}, ${company}`}>
    <button type="button" className="mcp-email__row" onClick={() => onOpenMail(item)} aria-expanded={open}
      aria-label={`${unread ? "Unread" : "Opened"}: ${item.email_subject || "no subject"} from ${company} for ${name}`}>
      <span className="mcp-email__top">
        <strong className="mcp-email__name" title={name}>{name}</strong>
        <span className={`mcp-state mcp-state--${unread ? "unread" : "read"}`}>{unread ? "Unread" : "Opened"}</span>
      </span>
      <span className="mcp-email__company" title={COMPANY_SOURCE[item.company_source] ? `${company} — ${COMPANY_SOURCE[item.company_source]}` : company}><Glyph name="building" size={15} />{company}{item.job_role ? <span className="mcp-email__role"> · {item.job_role}</span> : null}</span>
      <span className="mcp-email__subject" title={item.email_subject || undefined}>{item.email_subject || "(no subject)"}</span>
      {item.process?.merged && <span className="mcp-email__process" title={item.process.label}>{item.process.role} · {item.process.label}</span>}
      {item.process?.association && <span className="mcp-email__process mcp-email__process--unverified"
        title={item.process.association.evidence.join("; ")}>Unverified association · {item.process.association.name}</span>}
      <span className="mcp-email__foot">
        <StatusPill label={statusText(item)} evidence={evidence} tone={mailStatusTone(item)} />
        <span className="mcp-email__when">{mailWhen(item.email_received_at || item.created_at)}</span>
      </span>
    </button>
    {open && <MailContent item={item} content={content} onAction={onAction} />}
  </article>;
}

// A page lists its own category's mail only (6 Dec 2026). The server already
// sends only those (`classification_group`); this keeps a stale or foreign
// row -- a walk-in audit row, the other page's mail -- off the page and out
// of "Mark all as read" whatever a response holds.
export function inCategory(items, category) {
  return (items || []).filter((item) => mailAlertCategory(item) === category);
}

// One Download button; Excel and JSON inside it, each with the count it holds.
// While the page reloads under new filters it waits (6 Dec 2026): for that
// moment the counts were the old filters' and the file the new ones', so a
// reset from 15 alerts offered "JSON (15)" and downloaded 63.
function DownloadMenu({ count, downloading, waiting, onDownload }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  useEffect(() => {
    if (!open) return undefined;
    const close = (event) => { if (ref.current && !ref.current.contains(event.target)) setOpen(false); };
    const escape = (event) => { if (event.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", escape);
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", escape); };
  }, [open]);
  const pick = (format) => { setOpen(false); onDownload(format); };
  const disabled = !count || waiting || downloading !== null;
  // A menu open when the filters change closes: its counts are the old ones.
  useEffect(() => { if (disabled) setOpen(false); }, [disabled]);
  return <div className="mcp-download" ref={ref}>
    <button type="button" className="mcp-download__button" aria-haspopup="menu" aria-expanded={open && !disabled}
      disabled={disabled} onClick={() => setOpen((value) => !value)}>
      <Glyph name="download" size={20} />{downloading ? "Downloading…" : "Download"}<Glyph name="chevron" size={18} />
    </button>
    {open && !disabled && <div className="mcp-download__menu" role="menu" aria-label="Download format">
      <button type="button" role="menuitem" onClick={() => pick("xlsx")}><Glyph name="sheet" size={20} />Excel ({count})</button>
      <button type="button" role="menuitem" onClick={() => pick("json")}><Glyph name="braces" size={20} />JSON ({count})</button>
    </div>}
  </div>;
}

// The page's alert sound: Selection has the alarm's volume, mute and test;
// Interview the bell's mute and test. One state, shown as icons beside the
// list on wider screens and in the phone's ⋮ menu and filters sheet.
function useAlertSound() {
  const [alarm, setAlarm] = useState(getSelectionAlarmState);
  const [bellMuted, setBellMuted] = useState(isInterviewBellMuted);
  const [testing, setTesting] = useState(false);
  useEffect(() => subscribeSelectionAlarm(setAlarm), []);
  useEffect(() => subscribeInterviewBell(setBellMuted), []);
  const percent = Math.round((alarm.volume ?? 1) * 100);
  return {
    alarm, bellMuted, testing, percent,
    canTestAlarm: !(alarm.pending || []).length,
    toggleBell: () => { unlockNotificationSound(); setInterviewBellMuted(!bellMuted); },
    testBell: () => { unlockNotificationSound(); testInterviewBell(); },
    toggleAlarm: () => { unlockNotificationSound(); setSelectionAlarmMuted(!alarm.muted); },
    testAlarm: () => { unlockNotificationSound(); if (testing) { stopSelectionAlarmTest(); setTesting(false); } else { testSelectionAlarm(); setTesting(true); } },
    setVolume: (value) => setSelectionAlarmVolumeLevel(Number(value) / 100),
  };
}

function VolumeSlider({ sound }) {
  return <>
    <input type="range" min="0" max="100" step="5" value={sound.percent} aria-label="Selection alarm volume" aria-valuetext={`${sound.percent}%`}
      style={{ "--mcp-volume": `${sound.percent}%` }}
      onChange={(event) => sound.setVolume(event.target.value)} />
    <output>{sound.percent}%</output>
  </>;
}

// Mute is a pressed/unpressed button.
function SoundControls({ category, sound }) {
  const { alarm, bellMuted, testing } = sound;
  if (category === "interview") {
    return <div className="mcp-sound" role="group" aria-label="Interview alert sound">
      <span className="mcp-sound__label"><Glyph name="speaker" size={22} />Interview bell</span>
      <button type="button" className="mcp-icon-btn" aria-pressed={bellMuted} aria-label={bellMuted ? "Unmute interview bell" : "Mute interview bell"}
        title={bellMuted ? "Unmute" : "Mute"} onClick={sound.toggleBell}>
        <Glyph name={bellMuted ? "bellOff" : "bell"} size={22} />
      </button>
      <button type="button" className="mcp-icon-btn" aria-label="Test interview bell" title="Test bell"
        onClick={sound.testBell}><Glyph name="speaker" size={22} /></button>
    </div>;
  }
  return <div className="mcp-sound" role="group" aria-label="Selection alarm sound">
    <Glyph name="speaker" size={22} />
    <VolumeSlider sound={sound} />
    <button type="button" className="mcp-icon-btn" aria-pressed={!!alarm.muted} aria-label={alarm.muted ? "Unmute selection alarm" : "Mute selection alarm"}
      title={alarm.muted ? "Unmute" : "Mute"} onClick={sound.toggleAlarm}>
      <Glyph name="bellOff" size={22} />
    </button>
    {sound.canTestAlarm && <button type="button" className="mcp-icon-btn" aria-pressed={testing}
      aria-label={testing ? "Stop alarm test" : "Test alarm"} title={testing ? "Stop test" : "Test alarm"}
      onClick={sound.testAlarm}>
      <Glyph name="bell" size={22} />
    </button>}
  </div>;
}

// Phones: the same sound controls as ⋮ menu entries.
function soundMenu(category, sound) {
  if (category === "interview") return [
    { id: "bell-mute", label: "Mute interview bell", checked: !!sound.bellMuted, onSelect: sound.toggleBell },
    { id: "bell-test", label: "Test interview bell", onSelect: sound.testBell },
  ];
  return [
    { id: "alarm-mute", label: "Mute selection alarm", checked: !!sound.alarm.muted, onSelect: sound.toggleAlarm },
    ...(sound.canTestAlarm ? [{ id: "alarm-test", label: sound.testing ? "Stop alarm test" : "Test alarm", onSelect: sound.testAlarm }] : []),
  ];
}

export function MailCategoryPage({ category }) {
  const page = MAIL_CATEGORY_PAGES[category];
  const preferenceAccount = useContext(OperatorPreferenceScope);
  const [tile, setTile] = useChoicePreference(`mail-category.${category}.tab`, "all", CATEGORY_TILES.map(entry => entry.id));
  const [search, setSearch] = useState("");
  const { query: searchQuery, pending: searchPending } = useRequestSearch(search.trim());
  const [sort, setSort] = useChoicePreference(`mail-category.${category}.sort`, "newest", ["newest", "oldest"]);
  const [companyKey, setCompanyKey] = useState("");
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  // Interview Related lists every email on its own; Selection keeps its groups
  // unless the reader picks All Mails.
  const [selectionView, setSelectionView] = useChoicePreference("mail-category.selection.view", preferenceAccount ? SELECTION_VIEWS[0].id : storedSelectionView(), SELECTION_VIEWS.map(entry => entry.id));
  const perEmail = category === "interview" || (category === "selection" && selectionView === "mails");
  const [interviewPageSize, setInterviewPageSize] = useChoicePreference("mail-category.interview.page-size", preferenceAccount ? INTERVIEW_PAGE_SIZES[0] : storedInterviewPageSize(), INTERVIEW_PAGE_SIZES);
  const limit = perEmail ? interviewPageSize : PAGE_SIZE;
  const [data, setData] = useState({ groups: [], emails: [], total: 0, companies: [] });
  const [counts, setCounts] = useState({});
  const [emailCount, setEmailCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [updatedAt, setUpdatedAt] = useState(null);
  const [exportError, setExportError] = useState("");
  const [expanded, setExpanded] = useState(() => new Set());
  const [openCandidates, setOpenCandidates] = useState(() => new Set());
  const [histories, setHistories] = useState({});
  const [openMails, setOpenMails] = useState(() => new Set());
  const [contents, setContents] = useState({});
  const [downloading, setDownloading] = useState(null);
  const version = useRef(0);
  const listRequest = useRef(null);
  const statuses = useMemo(
    () => (CLASSIFICATION_GROUPS.find((group) => group.value === category)?.classifications || []),
    [category],
  );
  const filterParams = useMemo(() => ({
    classification_group: category, search: searchQuery, classification: status,
  }), [category, searchQuery, status]);
  const tileParams = (id) => (CATEGORY_TILES.find((t) => t.id === id) || CATEGORY_TILES[2]).params;
  // What a card's history is filtered by besides its category and company:
  // the tab, search and status, as the card's counts are (6 Dec 2026). A
  // history kept from other filters is not shown; it is asked for again.
  const historyFilters = useMemo(() => ({
    search: searchQuery, classification: status, ...(CATEGORY_TILES.find((t) => t.id === tile) || CATEGORY_TILES[2]).params,
  }), [searchQuery, status, tile]);
  const historySig = query(historyFilters);

  const loadHistory = useCallback(async (group) => {
    const key = groupKey(group);
    setHistories((value) => {
      const kept = value[key]?.sig === historySig ? value[key] : {};
      return { ...value, [key]: { ...kept, loading: !kept.items, error: "", sig: historySig } };
    });
    try {
      const body = await request(`/api/mail-monitoring/groups/emails?${historyQuery(group, category, historyFilters)}`);
      setHistories((value) => (value[key]?.sig !== historySig ? value
        : { ...value, [key]: { items: body.notifications || [], loading: false, error: "", sig: historySig } }));
    } catch (error) {
      setHistories((value) => (value[key]?.sig !== historySig ? value
        : { ...value, [key]: { ...value[key], loading: false, error: error?.message || "Emails could not be loaded." } }));
    }
  }, [category, historyFilters, historySig]);
  const historyOf = (group) => {
    const entry = histories[groupKey(group)];
    if (entry?.sig === historySig) return entry;
    return expanded.has(groupKey(group)) ? { loading: true } : undefined;
  };

  const load = useCallback(async ({ silent = false, since } = {}) => {
    const current = ++version.current;
    listRequest.current?.abort();
    if (searchPending) return;
    const controller = new AbortController();
    listRequest.current = controller;
    if (!silent) setLoading(true);
    try {
      const base = filterParams;
      const [groups, summary, tileCounts] = await Promise.all([
        perEmail
          // The company options come with the emails: they include companies
          // resolved from an alert's evidence, so those can be filtered too.
          ? request(`/api/mail-monitoring/emails?${query({ ...base, company_key: companyKey, ...tileParams(tile), sort, limit, offset })}`, { signal: controller.signal })
            .then((emails) => ({ emails: emails.emails || [], total: emails.total, companies: emails.companies || [] }))
          : request(`/api/mail-monitoring/groups?${query({ ...base, company_key: companyKey, ...tileParams(tile), sort, limit, offset, group_by: "candidate" })}`, { signal: controller.signal }),
        fetchMailSummary({ since }),
        // Every tile under the page's search, status and company, counted as
        // the list and the download select (6 Dec 2026: the counters and the
        // download ignored the company, so "Hitachi" listed 15 and said 71).
        request(`/api/mail-monitoring/category-counts?${query({ ...base, company_key: companyKey })}`, { signal: controller.signal }),
      ]);
      if (current !== version.current) return;
      setData({ groups: groups.groups || [], emails: groups.emails || [], total: Number(groups.total) || 0, companies: groups.companies || [] });
      setCounts(Object.fromEntries(CATEGORY_TILES.map((t) => [t.id, Number(tileCounts?.counts?.[t.id]) || 0])));
      setEmailCount(Number(tileCounts?.counts?.[tile]) || 0);
      setLoadError("");
      setUpdatedAt(new Date());
      publishMailUnread(summary.summary?.unread);
      publishMailCategoryUnread(summary.summary);
    } catch (error) {
      if (current === version.current && !silent) {
        setData((value) => ({ ...value, groups: [], emails: [], total: 0 }));
        setLoadError(error?.message || "Mail alerts could not be loaded.");
      }
    } finally {
      // Whichever load is the latest ends the loading state, silent or not: a
      // live update that overtook the first load used to leave the list
      // dimmed under its loader for good (24 Nov).
      if (current === version.current) setLoading(false);
    }
  }, [filterParams, companyKey, tile, offset, limit, perEmail, category, sort, searchPending]);

  useEffect(() => {
    // The summary is the same whatever the filters: a read already on its way
    // (the sidebar's, on opening) serves the first load and each filter change.
    load({ since: MOUNTED });
    return () => {
      version.current += 1;
      listRequest.current?.abort();
    };
  }, [load]);
  // An open card whose history was read under other filters reads it again.
  useEffect(() => {
    for (const group of data.groups) {
      const key = groupKey(group);
      if (expanded.has(key) && histories[key]?.sig !== historySig) loadHistory(group);
    }
  }, [data.groups, historySig]);
  useMailLive((event, meta) => {
    if (!["notification_created", "notification_updated", "important_mail_detected", "mail_retry_pending", "connected"].includes(event?.event)) return;
    load({ silent: true, since: meta?.at });
    for (const group of data.groups) if (expanded.has(groupKey(group))) loadHistory(group);
  });

  const reset = (apply) => (event) => { setOffset(0); apply(event.target.value); };
  const toggle = (group, force) => {
    const key = groupKey(group);
    const open = typeof force === "boolean" ? force : !expanded.has(key);
    setExpanded((value) => { const next = new Set(value); if (open) next.add(key); else next.delete(key); return next; });
    if (open) loadHistory(group);
  };
  // Opening a candidate shows each company's card. With one company, its
  // emails open too -- a second tap would add nothing; with several, the
  // companies are listed folded, each with its counts and status, and open
  // on their own.
  const toggleCandidate = (candidate) => {
    const open = !openCandidates.has(candidate.key);
    setOpenCandidates((value) => { const next = new Set(value); if (open) next.add(candidate.key); else next.delete(candidate.key); return next; });
    const [only] = candidate.groups;
    if (open && candidate.groups.length === 1 && !expanded.has(groupKey(only))) toggle(only, true);
  };
  const candidates = useMemo(() => groupsByCandidate(data.groups), [data.groups]);
  // Interview Related and Selection's All Mails: this page's category only.
  const emails = useMemo(() => inCategory(data.emails, category), [data.emails, category]);
  // Opening a mail shows its content inside the card and marks that one mail
  // read: the row, its group's counts and the tile at once, then the server's
  // own figures. Opening it again closes it.
  const loadContent = useCallback(async (item) => {
    setContents((value) => ({ ...value, [item.id]: { ...(value[item.id] || {}), loading: !value[item.id]?.email, error: "" } }));
    try {
      const body = await request(`/api/mail-monitoring/notifications/${item.id}/email`);
      setContents((value) => ({ ...value, [item.id]: { loading: false, email: body.email || null, gmail: body.gmail || null,
        error: body.email ? "" : "The original email body is unavailable." } }));
    } catch (error) {
      setContents((value) => ({ ...value, [item.id]: { loading: false, email: null, error: error?.message || "Unable to load the email." } }));
    }
  }, []);
  const openMail = useCallback(async (item) => {
    const closing = openMails.has(item.id);
    setOpenMails((value) => { const next = new Set(value); if (closing) next.delete(item.id); else next.add(item.id); return next; });
    if (closing) return;
    acknowledgeSelectionAlarm(item.id);
    if (!contents[item.id]?.email) loadContent(item);
    if (item.is_read) return;
    setHistories((value) => Object.fromEntries(Object.entries(value).map(([key, entry]) => [key, {
      ...entry, items: (entry.items || []).map((row) => (row.id === item.id ? { ...row, is_read: true } : row)),
    }])));
    setData((value) => ({ ...value, emails: value.emails.map((row) => (row.id === item.id ? { ...row, is_read: true } : row)), groups: value.groups.map((group) => (
      mailAlertCategory(item) === category && histories[groupKey(group)]?.items?.some((row) => row.id === item.id)
        ? {
          ...group, unread: Math.max(0, Number(group.unread) - 1), read: Number(group.read) + 1,
          ...(group.category_unread !== undefined ? {
            category_unread: Math.max(0, Number(group.category_unread) - 1), category_read: Number(group.category_read) + 1,
          } : {}),
        }
        : group)) }));
    try {
      await request(`/api/mail-monitoring/notifications/${item.id}/read`, { method: "POST", body: "{}" });
    } finally {
      load({ silent: true });
    }
  }, [openMails, contents, histories, load, loadContent, category]);
  const act = async (item, action) => {
    if (action !== "unread") acknowledgeSelectionAlarm(item.id);
    await request(`/api/mail-monitoring/notifications/${item.id}/${action}`, { method: "POST", body: "{}" });
    setOpenMails((value) => { const next = new Set(value); next.delete(item.id); return next; });
    for (const group of data.groups) if (expanded.has(groupKey(group))) loadHistory(group);
    load({ silent: true });
  };
  // Marks this card's mail read: this page's category only, never a mail the
  // other page lists (the server sends no other; `inCategory` makes sure).
  const markAllRead = async (group) => {
    const key = groupKey(group);
    const kept = histories[key]?.sig === historySig ? histories[key].items : null;
    const items = kept || (await request(`/api/mail-monitoring/groups/emails?${historyQuery(group, category, historyFilters)}`)).notifications || [];
    for (const item of inCategory(items, category).filter((row) => !row.is_read)) {
      acknowledgeSelectionAlarm(item.id);
      await request(`/api/mail-monitoring/notifications/${item.id}/read`, { method: "POST", body: "{}" });
    }
    if (expanded.has(key)) loadHistory(group);
    load({ silent: true });
  };
  const download = async (format) => {
    if (downloading) return;
    setDownloading(format);
    setExportError("");
    try {
      // The page's own rows (`view=category`): its category, tab, search,
      // status and company, so the file holds what the counter says.
      const params = query({ format, ...filterParams, company_key: companyKey, ...tileParams(tile), view: "category", sort });
      await downloadMailExport(params, format);
    } catch {
      setExportError("Could not download mail alerts. Try downloading again.");
    } finally {
      setDownloading(null);
    }
  };

  const filtered = Boolean(search.trim() || companyKey || status);
  const tileLabel = CATEGORY_TILES.find((t) => t.id === tile)?.label || "All Alerts";
  // On a phone both pages follow the Selection Related iPhone mockup (16 Nov
  // 2026): the five counters fit one row with short labels. Selection's search
  // also says what it searches. Wider screens keep the full wording.
  const phoneWidth = useMediaQuery("(max-width: 640px)");
  const phone = phoneWidth && category === "selection";
  // On a phone the company and status filters, Download and the sound
  // controls fold behind one Filters button beside the search, so the mails
  // start in the first half of the screen (owner, 29 Nov 2026).
  const [toolsOpen, setToolsOpen] = useState(false);
  const activeFilters = (companyKey ? 1 : 0) + (status ? 1 : 0);
  // Reset Filters (owner, 6 Dec 2026; the shared button since): search,
  // company, status and the alert tab back to their defaults in one click, and
  // the list back to its first page; the counters, the list and the download
  // follow, as they follow each filter. The All Mails / By Candidate view, the
  // page size and the alert sound are the reader's settings, not filters, and
  // stay as they are.
  const filterReset = useFilterReset([
    { value: search, initial: "", set: setSearch },
    { value: companyKey, initial: "", set: setCompanyKey },
    { value: status, initial: "", set: setStatus },
    { value: tile, initial: "all", set: setTile },
    { value: offset, initial: 0, set: setOffset, pagination: true },
  ]);
  const filterFields = <>
      <label className="mcp-select"><Glyph name="building" size={20} />
        <select aria-label="Company filter" value={companyKey} onChange={reset(setCompanyKey)}>
          <option value="">All Companies</option>
          {data.companies.map((row) => <option key={row.key} value={row.key}>{row.name}</option>)}
        </select>
        <Glyph name="chevron" size={18} />
      </label>
      <label className="mcp-select"><Glyph name="tag" size={20} />
        <select aria-label="Status filter" value={status} onChange={reset(setStatus)}>
          <option value="">All Status</option>
          {statuses.map((value) => <option key={value} value={value}>{displayLabel(value)}</option>)}
        </select>
        <Glyph name="chevron" size={18} />
      </label>
  </>;
  const sound = useAlertSound();
  // Phones (13 Dec 2026 mockup, under 768px): the search is the header's
  // search icon, Refresh and Filters sit in the list's title bar, the
  // company, status, sort and alarm volume in a sheet, and Download and the
  // sound in its ⋮ menu. The same state drives both layouts.
  const phoneLayout = useMediaQuery(PHONE_QUERY);
  const [sheetOpen, setSheetOpen] = useState(false);
  const closeSheet = useCallback(() => setSheetOpen(false), []);
  const sortField = <label className="mcp-select mcp-select--sort">
    <select aria-label="Sort" value={sort} onChange={reset(setSort)}>
      <option value="newest">Newest first</option>
      <option value="oldest">Oldest first</option>
    </select>
    <Glyph name="chevron" size={18} />
  </label>;
  const downloadOff = !emailCount || loading || searchPending || downloading !== null;
  const phoneMenu = [
    { id: "xlsx", label: downloading === "xlsx" ? "Downloading…" : `Download Excel (${emailCount || 0})`, onSelect: () => download("xlsx"), disabled: downloadOff },
    { id: "json", label: downloading === "json" ? "Downloading…" : `Download JSON (${emailCount || 0})`, onSelect: () => download("json"), disabled: downloadOff },
    ...soundMenu(category, sound),
  ];
  // Phones (11 Dec 2026): pull-to-refresh runs this page's Refresh; the
  // header's search icon edits this page's search.
  useMobilePage({
    search: { value: search, onChange: (value) => { setOffset(0); setSearch(value); },
      placeholder: category === "selection" ? "Search mail alerts..." : "Search", label: "Search notifications" },
    onRefresh: () => load(),
  });
  return <section className={`mcp mcp--${category}${phone && !toolsOpen ? " mcp--tools-closed" : ""}`}>
    <div className="mcp-tiles" role="tablist" onKeyDown={handleTabListKeys} aria-label={`${page.title} tabs`}>
      {CATEGORY_TILES.map((t) => <button key={t.id} type="button" role="tab" aria-selected={tile === t.id} tabIndex={(tile === t.id) ? 0 : -1}
        title={t.id === "retry" ? `${CATEGORY_NAME[category]} alerts waiting for AI retry` : `${t.label} ${CATEGORY_NAME[category]} alerts`}
        className={`mcp-tile mcp-tile--${t.id}${tile === t.id ? " mcp-tile--active" : ""}`}
        onClick={() => { setTile(t.id); setOffset(0); }}>
        <span className="mcp-tile__icon"><Glyph name={(phoneWidth && t.phoneIcon) || t.icon} size={22} /></span>
        <span className="mcp-tile__text"><span className="mcp-tile__label">{(phoneWidth && t.short) || t.label}</span><span className="mcp-tile__count">{counts[t.id] ?? 0}</span></span>
      </button>)}
    </div>

    {phoneLayout && <MobileSectionBar
      title={`${CATEGORY_NAME[category]} Alerts`}
      count={loading ? undefined : data.total}
      updated={updatedAt ? `Updated ${formatIstTime(updatedAt, { second: undefined })}` : ""}
      onRefresh={() => load()}
      refreshing={loading}
      onFilters={() => setSheetOpen(true)}
      filterCount={activeFilters}
      filtersOpen={sheetOpen}
      menu={phoneMenu}
      menuLabel="Download and sound"
    />}
    {phoneLayout && <MobileSheet open={sheetOpen} title="Filters and sort" onClose={closeSheet}
      className="mcp-filter-sheet" labelledBy={`mcp-${category}-sheet-title`}
      footer={<>
        <button type="button" className="m-sheet__secondary" onClick={filterReset.reset} disabled={!filterReset.active}>Reset</button>
        <button type="button" className="m-sheet__primary" onClick={closeSheet}>Done</button>
      </>}>
      <MobileSheetSection title="Filters">
        <div className="mcp-sheet-fields">{filterFields}</div>
      </MobileSheetSection>
      <MobileSheetSection title="Sort">
        <div className="mcp-sheet-fields">{sortField}</div>
      </MobileSheetSection>
      {category === "selection" && <MobileSheetSection title="Alarm volume">
        <div className="mcp-sound mcp-sound--sheet"><Glyph name="speaker" size={22} /><VolumeSlider sound={sound} /></div>
      </MobileSheetSection>}
    </MobileSheet>}

    {!phoneLayout && <div className="mcp-filters">
      <label className="mcp-search">
        <Glyph name="search" size={20} />
        <input aria-label="Search notifications" placeholder={phone ? "Search mail alerts..." : "Search"} value={search} onChange={reset(setSearch)} />
      </label>
      {phone && <button type="button" className={`mcp-more${toolsOpen ? " mcp-more--open" : ""}${activeFilters ? " mcp-more--active" : ""}`}
        aria-expanded={toolsOpen} aria-label={`Filters, download and sound${activeFilters ? `, ${activeFilters} filter${activeFilters === 1 ? "" : "s"} on` : ""}`}
        onClick={() => setToolsOpen((value) => !value)}>
        <Glyph name="tag" size={18} />Filters{activeFilters ? <b className="mcp-more__count">{activeFilters}</b> : null}<Glyph name="chevron" size={16} />
      </button>}
      {phone ? filterFields : <FilterDisclosure count={activeFilters}>{filterFields}</FilterDisclosure>}
      {sortField}
      <ResetFilters filters={filterReset} className="mcp-reset" iconSize={18}
        title="Clear the search, company, status and alert category" />
    </div>}

    {!phoneLayout && <div className="mcp-tools">
      <button type="button" className="mcp-icon-btn" onClick={() => load()} disabled={loading}>Refresh</button>
      {updatedAt && <small title="Last updated in IST">Updated {formatIstTime(updatedAt, { second: undefined })}</small>}
      <DownloadMenu count={emailCount} downloading={downloading} waiting={loading || searchPending} onDownload={download} />
      <SoundControls category={category} sound={sound} />
    </div>}

    {/* On a phone the title bar names and counts the list, so this row keeps
        only Selection's All Mails / By Candidate switch. */}
    {(!phoneLayout || category === "selection") && <div className={`mcp-results${phoneLayout ? " mcp-results--phone" : ""}`}>
      {!phoneLayout && <h2><Glyph name="mail" size={24} />{CATEGORY_NAME[category]} Alerts</h2>}
      {category === "selection" && <div className="mcp-view" role="tablist" onKeyDown={handleTabListKeys} aria-label="Show alerts">
      {SELECTION_VIEWS.map((view) => <button key={view.id} type="button" role="tab" aria-selected={selectionView === view.id} tabIndex={(selectionView === view.id) ? 0 : -1}
        className={`mcp-view__option${selectionView === view.id ? " mcp-view__option--active" : ""}`}
        onClick={() => { if (view.id === selectionView) return; setData((value) => ({ ...value, groups: [], emails: [], total: 0 })); setOffset(0); setSelectionView(view.id); if (!preferenceAccount) storeSelectionView(view.id); }}>
        <Glyph name={view.id === "mails" ? "mail" : "layers"} size={17} />{view.label}
      </button>)}
    </div>}
      {!phoneLayout && <span>{plural(data.total, perEmail ? "Email" : "Candidate")}</span>}
    </div>}

    <div className={`mcp-list${loading ? " is-loading" : ""}`}>
      {loading && <OverlayLoader label="Loading alerts…" />}
      {exportError && <p className="mcp-empty" role="alert">{exportError}</p>}
      {!loading && loadError && <div className="mcp-empty" role="alert"><strong>Mail alerts could not be loaded.</strong><span>{loadError}</span><button type="button" onClick={() => load()}>Retry</button></div>}
      {!loading && !loadError && !(perEmail ? emails : data.groups).length && <div className="mcp-empty">
        <strong>{filtered ? "No alerts match these filters." : tile === "unread" ? page.emptyUnread : tile === "retry" ? "No alerts are waiting for AI retry." : tile === "booking" ? "No automatic booking has failed." : page.emptyAll}</strong>
        <span>{filtered ? "Try another search, or reset the filters." : tile === "retry" ? "Mails the AI could not read yet appear here until a retry succeeds." : tile === "booking" ? "Mails read correctly whose interview could not be booked, cancelled or moved appear here, with the reason." : page.arriving}</span>
        {filtered && <ResetFilters filters={filterReset} />}
      </div>}
      {perEmail && emails.map((item) => <EmailCard key={item.id} item={item} open={openMails.has(item.id)}
        content={contents[item.id]} onOpenMail={openMail} onAction={act} />)}
      {!perEmail && candidates.map((candidate) => <CandidateCard key={candidate.key} candidate={candidate} category={category}
        expanded={openCandidates.has(candidate.key)} onToggle={() => toggleCandidate(candidate)}>
        {withAssociations(candidate.groups).map((group) => <GroupCard key={groupKey(group)} group={group} nested alone={candidate.groups.length === 1}
          conversation={!group.company_name && candidate.groups.filter((g) => !g.company_name).length > 1 ? group.latest_subject || "" : ""}
          category={category} expanded={expanded.has(groupKey(group))} onToggle={(force) => toggle(group, force)}
          history={historyOf(group)} openMails={openMails} contents={contents} onOpenMail={openMail}
          onAction={act} onMarkAllRead={() => markAllRead(group)} />)}
      </CandidateCard>)}
    </div>
    {(data.total > limit || (perEmail && data.total > INTERVIEW_PAGE_SIZES[0])) && <footer className="mcp-pages">
      <button type="button" disabled={offset === 0} onClick={() => setOffset((value) => Math.max(0, value - limit))}>Previous</button>
      <span>{offset + 1}–{Math.min(offset + limit, data.total)} of {data.total} · {tileLabel}</span>
      <button type="button" disabled={offset + limit >= data.total} onClick={() => setOffset((value) => value + limit)}>Next</button>
      {perEmail && <label className="mcp-pages__size">Per page
        <select value={interviewPageSize} aria-label="Emails per page"
          onChange={(event) => { const value = Number(event.target.value); setInterviewPageSize(value); if (!preferenceAccount) storeInterviewPageSize(value); setOffset(0); }}>
          {INTERVIEW_PAGE_SIZES.map((size) => <option key={size} value={size}>{size}</option>)}
        </select>
      </label>}
    </footer>}
  </section>;
}

export default MailCategoryPage;
