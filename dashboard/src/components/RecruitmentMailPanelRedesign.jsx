import { useChoicePreference } from "../hooks/useOperatorPreference.js";
import { handleTabListKeys } from "./ui/Tabs.jsx";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { API } from "../config.js";
import { formatIstDate, formatIstTime, istDayIso, parseInstant } from "../utils/istTime.js";
import { useConfirm } from "../context/ConfirmContext.jsx";
import { mailboxUiStatus, reconnectWorklist } from "../utils/mailboxStatus.js";
import { publishGmailExpired } from "../notifications/gmailExpired.js";
import { ButtonContent, InlineLoader, OverlayLoader } from "../Loader.jsx";
import { ReconnectWorklist } from "./ReconnectWorklist.jsx";
import { useReconnectStatus } from "../hooks/useReconnectStatus.js";
import { readMailboxHealth } from "../notifications/mailboxHealth.js";
import { ResetFilters, useFilterReset } from "./ui/ResetFilters.jsx";
import { EmploymentRelationshipsReview } from "./EmploymentRelationshipsReview.jsx";
import { designationName } from "../designations/designationsApi.js";
import { ContactActions } from "./ui/ContactActions.jsx";
import { useMobilePage } from "./mobile/MobilePage.jsx";
import { PHONE_QUERY, useMediaQuery } from "../utils/useMediaQuery.js";

const request = async (path, options = {}) => {
  const isGet = !options.method || options.method === "GET";
  const join = path.includes("?") ? "&" : "?";
  const response = await fetch(
    `${API}${isGet ? `${path}${join}_offerReview=offer_review_cleanup_v1` : path}`,
    {
      credentials: "include",
      cache: isGet ? "no-store" : undefined,
      headers: {
        "Content-Type": "application/json",
        ...(options.headers || {}),
      },
      ...options,
    },
  );
  const body = await response.json().catch(() => ({}));
  if (!response.ok)
    throw new Error(body.detail || body.message || "Request failed");
  return body;
};


const human = (value) =>
  String(value || "")
    .replaceAll("_", " ")
    .toLowerCase()
    .replace(/\b\w/g, (c) => c.toUpperCase());


const formatTime = (value) => {
  const date = parseInstant(value);
  if (!date) return "Never";
  const label = istDayIso(date) === istDayIso() ? "Today" : formatIstDate(date);
  return `${label}, ${formatIstTime(date, { second: undefined })}`;
};


const initials = (name) =>
  String(name || "?")
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => part[0])
    .join("")
    .toUpperCase();


export function SummaryCard({
  tone,
  icon,
  value,
  title,
  subtitle,
  onClick,
  active,
}) {
  return (
    <article
      className={`sot-summary-card is-${tone}${active ? " is-active" : ""}${onClick ? " is-clickable" : ""}`}
      onClick={onClick}
      role={onClick ? "button" : undefined}
      tabIndex={onClick ? 0 : undefined}
      aria-pressed={onClick ? active : undefined}
      onKeyDown={
        onClick
          ? (event) => {
              if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                onClick();
              }
            }
          : undefined
      }
    >
      <span className="sot-summary-icon" aria-hidden="true">
        {icon}
      </span>
      <div>
        <strong>{value ?? 0}</strong>
        <h3>{title}</h3>
        {subtitle && <p>{subtitle}</p>}
      </div>
    </article>
  );
}

export function MailboxMetric({ icon, label, value, tone = "blue" }) {
  return (
    <article className={`sot-mailbox-metric is-${tone}`}>
      <span>{icon}</span>
      <div>
        <small>{label}</small>
        <strong>{value}</strong>
      </div>
    </article>
  );
}

export function StatusBadge({ status }) {
  const normalized =
    {
      RECONNECT_REQUIRED: "Reconnect Required",
      PAUSED: "Monitoring Paused",
      SYNC_QUEUED: "Sync Queued",
      SYNCING: "Syncing Emails",
      CONNECTED: "Monitoring Active",
      // A closed, rejected or dropped candidate. The row and its history
      // stay; it simply is not active work and is not counted as any.
      MONITORING_ENDED: "Candidate Closed",
    }[status] || human(status);
  return (
    <span className={`sot-status-badge is-${status.toLowerCase()}`}>
      <i />
      {normalized}
    </span>
  );
}

export function FilterButton({ active, children, onClick }) {
  return (
    <button
      className={`sot-filter-button ${active ? "active" : ""}`}
      onClick={onClick}
    >
      {children}
    </button>
  );
}

export function SearchInput({ value, onChange }) {
  return (
    <label className="sot-search">
      <span aria-hidden="true">⌕</span>
      <input
        value={value}
        onChange={(e) => onChange(e.target.value)}
        aria-label="Search candidate or Gmail account"
        placeholder="Search…"
      />
    </label>
  );
}

export function ActionMenu({ row, busy, onAction }) {
  // Reconnect is not offered here: a row that needs it carries its own
  // button beside this menu, in the same Actions cell. Two clicks apart,
  // same action, same condition -- the visible one is the one to keep.
  const selectAction = (event, action) => {
    event.currentTarget.closest("details")?.removeAttribute("open");
    onAction(action, row);
  };
  return (
    <details className="sot-action-menu">
      <summary aria-label={`More actions for ${row.candidate.name}`}>
        •••
      </summary>
      <div>
        <button
          disabled={busy}
          onClick={(event) => selectAction(event, "verify")}
        >
          Verify Connection
        </button>
        <button
          disabled={busy}
          onClick={(event) => selectAction(event, "sync")}
        >
          Sync Now
        </button>
        <button
          disabled={busy}
          onClick={(event) =>
            selectAction(
              event,
              row.mailbox.monitoring_enabled ? "pause" : "resume",
            )
          }
        >
          {row.mailbox.monitoring_enabled
            ? "Pause Monitoring"
            : "Resume Monitoring"}
        </button>
        <button
          disabled={busy}
          className="danger"
          onClick={(event) => selectAction(event, "disconnect")}
        >
          Disconnect Gmail
        </button>
      </div>
    </details>
  );
}

export function MailboxRow({ row, busy, onAction }) {
  const syncStatus = String(row.stats.latest_sync_status || "").toUpperCase();
  const syncActive = ["QUEUED", "RUNNING"].includes(syncStatus);
  return (
    <>
      <tr className="sot-mailbox-row">
        <td data-label="Candidate">
          <div className="sot-candidate">
            <span className="sot-avatar">{initials(row.candidate.name)}</span>
            <div>
              <strong>{row.candidate.name}</strong>
              {/* Call / WhatsApp and the candidate id are on separate lines.
                  This table is used to diagnose duplicate identities, so two
                  candidate rows that share a phone number must stay visually
                  distinguishable by their real candidate id. */}
              <ContactActions
                className="sot-contact"
                phone={row.candidate.phone}
                name={row.candidate.name}
                fallback={<small>Phone: Not added</small>}
              />
              <small>Candidate ID: {row.candidate.id}</small>
            </div>
          </div>
        </td>
        <td data-label="Gmail Account">{row.mailbox.email_address}</td>
        <td data-label="Status">
          <StatusBadge status={row.uiStatus} />
        </td>
        <td data-label="Last Sync">
          {syncActive ? (
            <span className="sot-sync-progress" role="status">
              <i />
              {syncStatus === "RUNNING"
                ? "Processing emails…"
                : "Waiting to start…"}
            </span>
          ) : (
            formatTime(row.mailbox.last_successful_sync_at)
          )}
        </td>
        <td data-label="Actions">
          <div className="sot-row-actions">
            {/* An expired Gmail is said once, by the Reconnect Required badge;
                its one action sits here in the row's own Actions cell. The
                red warning row that repeated it under every expired mailbox
                is gone (12 Oct). */}
            {row.uiStatus === "RECONNECT_REQUIRED" && (
              <button
                type="button"
                className="sot-reconnect-button"
                disabled={busy}
                onClick={() => onAction("reconnect", row)}
              >
                Reconnect Gmail
              </button>
            )}
            <ActionMenu row={row} busy={busy} onAction={onAction} />
          </div>
        </td>
      </tr>
    </>
  );
}

export function MailboxTable({ rows, busy, onAction }) {
  return (
    // Focusable so a keyboard can scroll it sideways when it overflows.
    <div className="sot-table-wrap" tabIndex={0} role="region" aria-label="Connected Gmail accounts">
      <table className="sot-mailbox-table">
        <thead>
          <tr>
            <th>Candidate</th>
            <th>Gmail Account</th>
            <th>Status</th>
            <th>Last Sync</th>
            <th>Actions</th>
          </tr>
        </thead>
        <tbody>
          {rows.length ? (
            rows.map((row) => (
              <MailboxRow
                key={row.mailbox.id}
                row={row}
                busy={busy}
                onAction={onAction}
              />
            ))
          ) : (
            <tr>
              <td colSpan={5} className="sot-empty">
                No mailboxes match this view.
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}

export function PendingMailboxTable({ candidates, busy, onConnect }) {
  return (
    <div className="sot-table-wrap" tabIndex={0} role="region" aria-label="Candidates waiting to connect Gmail">
      <table className="sot-mailbox-table sot-pending-mailbox-table">
        <thead>
          <tr>
            <th>Candidate</th>
            <th>Phone</th>
            <th>Technical Designation</th>
            <th>Email on profile</th>
            <th>Action</th>
          </tr>
        </thead>
        <tbody>
          {candidates.length ? (
            candidates.map((candidate) => (
              <tr key={candidate.id}>
                <td data-label="Candidate">
                  <div className="sot-candidate">
                    <span className="sot-avatar">
                      {initials(candidate.name)}
                    </span>
                    <div>
                      <strong>{candidate.name}</strong>
                      <small>Profile in progress</small>
                    </div>
                  </div>
                </td>
                <td data-label="Phone">
                  <ContactActions phone={candidate.phone} name={candidate.name} fallback="Not added" />
                </td>
                <td data-label="Designation">
                  {designationName(candidate)}
                </td>
                <td data-label="Email on profile">
                  {candidate.email ||
                    candidate.email_address ||
                    candidate.gmail_address ||
                    candidate.candidate_email ||
                    "Not added"}
                </td>
                <td data-label="Action">
                  <button
                    type="button"
                    className="sot-link-gmail-button"
                    disabled={busy}
                    onClick={() => onConnect(candidate)}
                  >
                    Link Gmail
                  </button>
                </td>
              </tr>
            ))
          ) : (
            <tr>
              <td colSpan={5} className="sot-empty">
                Every in-progress profile candidate has a linked Gmail account.
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}

export function AdvancedToolsAccordion({
  rows,
  candidateId,
  onCandidate,
  range,
  onRange,
  onRescan,
  busy,
}) {
  const selected = rows.find((row) => row.candidate.id === candidateId);
  return (
    <details className="sot-advanced-tools">
      <summary>
        <span className="sot-tool-icon">⌕</span>
        <div>
          <strong>Advanced Mailbox Tools</strong>
        </div>
        <b>⌄</b>
      </summary>
      <div className="sot-advanced-content">
        <label>
          Mailbox
          <select
            value={candidateId}
            onChange={(e) => onCandidate(e.target.value)}
          >
            <option value="">Select mailbox</option>
            {rows.map((row) => (
              <option key={row.mailbox.id} value={row.candidate.id}>
                {row.candidate.name} · {row.mailbox.email_address}
              </option>
            ))}
          </select>
        </label>
        <label>
          From date
          <input
            type="date"
            value={range.range_start}
            max={range.range_end}
            onChange={(e) => onRange({ ...range, range_start: e.target.value })}
          />
        </label>
        <label>
          To date
          <input
            type="date"
            value={range.range_end}
            min={range.range_start}
            onChange={(e) => onRange({ ...range, range_end: e.target.value })}
          />
        </label>
        <button
          className="sot-primary-button"
          disabled={!selected || busy}
          onClick={onRescan}
        >
          Reprocess Stored Emails
        </button>
        {selected && (
          <dl>
            <div>
              <dt>Last successful synchronization</dt>
              <dd>{formatTime(selected.mailbox.last_successful_sync_at)}</dd>
            </div>
            <div>
              <dt>Latest synchronization error</dt>
              <dd>{selected.mailbox.last_error_message || "None"}</dd>
            </div>
          </dl>
        )}
      </div>
    </details>
  );
}


// Daily Ops opens on a booking the same way Mail Alerts sends it there.
function openBooking(bookingId, candidateId) {
  window.dispatchEvent(new CustomEvent("teleautomation:navigate", {
    detail: { view: "daily-ops", bookingId, candidateId },
  }));
}

// One entry per happening, from /api/candidates/{id}/timeline: bookings, moves,
// replacements, attendance marks, payments and the candidate's mail, newest
// first. An alert and the recruitment event it was raised for arrive as one
// entry, so a mail is never listed twice.
export function CandidateOutcomes({
  offers,
  selectedId,
  timeline,
  onEvidence,
}) {
  return (
    <section className="sot-content-card">
      <header>
        <div>
          <h2>Candidate history</h2>
        </div>
      </header>
      <div className="sot-candidate-details">
        <div>
          <h3>Candidate timeline</h3>
          {timeline.length ? (
            <ol className="sot-timeline">
              {timeline.map((entry) => (
                <li
                  key={`${entry.kind}:${entry.booking_id || entry.mail_id || entry.event_id || ""}:${entry.at}`}
                  data-kind={entry.kind}
                >
                  <time>{formatTime(entry.at)}</time>
                  <strong>{entry.title}</strong>
                  {entry.detail && <span>{entry.detail}</span>}
                  <small>{entry.source}</small>
                  {(entry.event_id || entry.booking_id) && (
                    <div className="sot-timeline__actions">
                      {entry.event_id && (
                        <button type="button" onClick={() => onEvidence(entry.event_id)}>
                          View evidence
                        </button>
                      )}
                      {entry.booking_id && (
                        <button type="button" onClick={() => openBooking(entry.booking_id, selectedId)}>
                          View booking
                        </button>
                      )}
                    </div>
                  )}
                </li>
              ))}
            </ol>
          ) : (
            <p className="sot-empty">Nothing recorded for this candidate yet.</p>
          )}
        </div>
        <div>
          <h3>Offer cases</h3>
          {offers
            .filter((offer) => offer.candidate_id === selectedId)
            .map((offer) => (
              <article className="sot-offer-case" key={offer.id}>
                <strong>{offer.company_name || "Unknown company"}</strong>
                <span>{offer.job_title || "Unknown role"}</span>
                <small>
                  {human(offer.verification_status)} ·{" "}
                  {Math.round(Number(offer.confidence) * 100)}%
                </small>
                {offer.verification_status === "PENDING_REVIEW" && (
                  <small>Automatic verification pending</small>
                )}
              </article>
            ))}
        </div>
      </div>
    </section>
  );
}


export default function RecruitmentMailPanelRedesign() {
  const today = istDayIso();
  const { confirm } = useConfirm();
  const [candidates, setCandidates] = useState([]);
  const [mailboxes, setMailboxes] = useState([]);
  const [candidateId, setCandidateId] = useState("");
  const [search, setSearch] = useState("");
  const [mailboxListMode, setMailboxListMode] = useChoicePreference("ai-mail.mailbox-view", "linked", ["linked", "pending", "reconnect"]);
  const reconnectAutomation = useReconnectStatus(mailboxListMode === "reconnect");
  const [showAddMailbox, setShowAddMailbox] = useState(false);
  const [newMailboxCandidateId, setNewMailboxCandidateId] = useState("");
  const [newMailboxEmail, setNewMailboxEmail] = useState("");
  const [message, setMessage] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [updatedAt, setUpdatedAt] = useState(null);
  const loadInFlight = useRef(null);
  const activeSyncRefreshInFlight = useRef(false);

  const load = useCallback(async ({ showLoader = false } = {}) => {
    if (loadInFlight.current) return loadInFlight.current;
    if (showLoader) setLoading(true);
    const operation = (async () => {
      try {
      setMessage("");
      const [people, mailboxOverview] = await Promise.all([
        request("/candidates?view=mailbox-picker"),
        request("/api/candidate-mailboxes/overview"),
      ]);
      const candidateList = people.candidates || [];
      const candidatesById = new Map(
        candidateList.map((candidate) => [String(candidate.id), candidate]),
      );
      const mailboxRows = (mailboxOverview.mailboxes || [])
        .map((entry) => {
          const mailbox = entry.mailbox || entry;
          // Mailboxes connected before duplicate candidate rows were merged
          // can retain the legacy row id.  The API exposes the canonical id so
          // those valid Gmail accounts remain visible in the current roster.
          const candidate =
            candidatesById.get(String(mailbox.canonical_candidate_id || "")) ||
            candidatesById.get(String(mailbox.candidate_id));
          return candidate
            ? { candidate, mailbox, stats: entry.stats || {} }
            : null;
        })
        .filter(Boolean);
      setCandidates(candidateList);
      setMailboxes(mailboxRows);
      setUpdatedAt(new Date());
      } catch (error) {
        setMessage(error.message);
      } finally {
        setLoading(false);
      }
    })();
    loadInFlight.current = operation;
    try {
      return await operation;
    } finally {
      loadInFlight.current = null;
    }
  }, []);

  useEffect(() => {
    load({ showLoader: true });
  }, [load]);
  useEffect(() => {
    let stopped = false;
    const refreshMailboxHealth = async () => {
      try {
        const body = await readMailboxHealth();
        if (stopped) return;
        const healthById = new Map(
          (body.mailboxes || []).map((mailbox) => [String(mailbox.id), mailbox]),
        );
        setMailboxes((current) =>
          current.map((row) => {
            const health = healthById.get(String(row.mailbox.id));
            return health ? { ...row, mailbox: { ...row.mailbox, ...health } } : row;
          }),
        );
      } catch {
        /* The full page load remains the fallback when health polling fails. */
      }
    };
    const timer = window.setInterval(() => {
      if (!document.hidden) refreshMailboxHealth();
    }, 30000);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, []);
  const activeSyncSignature = mailboxes
    .filter((row) =>
      ["QUEUED", "RUNNING"].includes(
        String(row.stats.latest_sync_status || "").toUpperCase(),
      ),
    )
    .map((row) => `${row.mailbox.id}:${row.stats.latest_sync_status}`)
    .join("|");
  useEffect(() => {
    if (!activeSyncSignature) return undefined;
    const refreshActiveSyncs = async () => {
      if (activeSyncRefreshInFlight.current) return;
      activeSyncRefreshInFlight.current = true;
      try {
        const body = await request(
          `/api/candidate-mailboxes/overview?_=${Date.now()}`,
        );
        const overviewById = new Map(
          (body.mailboxes || []).map((entry) => [
            String((entry.mailbox || entry).id),
            entry,
          ]),
        );
        setMailboxes((current) =>
          current.map((row) => {
            const entry = overviewById.get(String(row.mailbox.id));
            return entry
              ? {
                  ...row,
                  mailbox: { ...row.mailbox, ...(entry.mailbox || entry) },
                  stats: entry.stats || {},
                }
              : row;
          }),
        );
      } catch {
        /* The normal refresh button remains available when polling fails. */
      } finally {
        activeSyncRefreshInFlight.current = false;
      }
    };
    // Progress nobody can see is not worth a request every three seconds.
    const timer = window.setInterval(() => {
      if (!document.hidden) refreshActiveSyncs();
    }, 3000);
    return () => window.clearInterval(timer);
  }, [activeSyncSignature]);
  const run = async (action, feedback = {}) => {
    setBusy(true);
    setMessage("");
    setNotice(feedback.started || "");
    try {
      const result = await action();
      await load();
      setNotice(
        typeof feedback.success === "function"
          ? feedback.success(result)
          : feedback.success || "",
      );
      return result;
    } catch (error) {
      setNotice("");
      setMessage(error.message);
      return null;
    } finally {
      setBusy(false);
    }
  };
  const reconnect = (row) =>
    run(async () => {
      const redirect_uri = `${window.location.origin}/api/candidate-mailboxes/oauth/google/callback`;
      const result = await request(
        `/api/candidates/${row.candidate.id}/mailbox/connect`,
        {
          method: "POST",
          body: JSON.stringify({
            email_address: row.mailbox.email_address,
            redirect_uri,
          }),
        },
      );
      window.location.assign(result.authorization_url);
    });
  const connectNewMailbox = (event) => {
    event.preventDefault();
    const email = newMailboxEmail.trim().toLowerCase();
    if (!newMailboxCandidateId || !email) return;
    run(async () => {
      const redirect_uri = `${window.location.origin}/api/candidate-mailboxes/oauth/google/callback`;
      await request(`/candidates/${newMailboxCandidateId}`, {
        method: "PATCH",
        body: JSON.stringify({ email }),
      });
      const result = await request(
        `/api/candidates/${newMailboxCandidateId}/mailbox/connect`,
        {
          method: "POST",
          body: JSON.stringify({ email_address: email, redirect_uri }),
        },
      );
      if (!result.authorization_url)
        throw new Error("Google authorization could not be started");
      window.location.assign(result.authorization_url);
    });
  };
  const selectNewMailboxCandidate = (candidateId) => {
    setNewMailboxCandidateId(candidateId);
    const candidate = candidates.find(
      (row) => String(row.id) === String(candidateId),
    );
    // Check if this candidate already has mailboxes — if so, clear the field
    // so the user must type the new address rather than accidentally re-adding the same one
    const alreadyHasMailbox = mailboxes.some(
      (row) => String(row.candidate.id) === String(candidateId),
    );
    if (alreadyHasMailbox) {
      setNewMailboxEmail("");
    } else {
      setNewMailboxEmail(
        String(
          candidate?.email ||
            candidate?.email_address ||
            candidate?.gmail_address ||
            candidate?.candidate_email ||
            "",
        )
          .trim()
          .toLowerCase(),
      );
    }
  };
  const startPendingMailboxConnection = (candidate) => {
    selectNewMailboxCandidate(candidate.id);
    setShowAddMailbox(true);
  };
  const disconnect = async (row) => {
    const ok = await confirm({
      title: "Disconnect Gmail?",
      message:
        "Monitoring will stop and the stored OAuth credential will be removed.",
      confirmLabel: "Disconnect",
      variant: "danger",
    });
    if (ok)
      run(
        () =>
          request(
            `/api/candidates/${row.candidate.id}/mailbox?mailbox_id=${encodeURIComponent(row.mailbox.id)}`,
            {
              method: "DELETE",
            },
          ),
        {
          started: `Disconnecting ${row.candidate.name}'s Gmail (${row.mailbox.email_address})…`,
          success: `${row.candidate.name}'s Gmail (${row.mailbox.email_address}) was disconnected.`,
        },
      );
  };
  const mailboxAction = (action, row) => {
    if (action === "reconnect") return reconnect(row);
    if (action === "disconnect") return disconnect(row);
    if (action === "verify")
      return run(
        () =>
          request(`/api/candidates/${row.candidate.id}/mailbox/verify`, {
            method: "POST",
            body: JSON.stringify({ mailbox_id: row.mailbox.id }),
          }),
        {
          started: `Verifying ${row.candidate.name}'s Gmail connection…`,
          success: `${row.candidate.name}'s Gmail connection is verified and healthy.`,
        },
      );
    if (action === "sync")
      return run(
        () =>
          request(`/api/candidates/${row.candidate.id}/mailbox/sync`, {
            method: "POST",
            body: JSON.stringify({ mailbox_id: row.mailbox.id }),
          }),
        {
          started: `Requesting a mailbox sync for ${row.candidate.name}…`,
          success: `${row.candidate.name}'s mailbox sync is queued. Progress will update automatically.`,
        },
      );
    return run(
      () =>
        request(`/api/candidates/${row.candidate.id}/mailbox/settings`, {
          method: "PATCH",
          body: JSON.stringify({
            mailbox_id: row.mailbox.id,
            monitoring_enabled: action === "resume",
          }),
        }),
      {
        started:
          action === "resume"
            ? `Starting monitoring for ${row.candidate.name}…`
            : `Pausing monitoring for ${row.candidate.name}…`,
        success:
          action === "resume"
            ? `Monitoring is active for ${row.candidate.name}.`
            : `Monitoring is paused for ${row.candidate.name}.`,
      },
    );
  };

  const allRows = useMemo(
    () =>
      mailboxes.map((row) => {
        const syncStatus = String(
          row.stats.latest_sync_status || "",
        ).toUpperCase();
        // Connection state is decided before sync-job state; see
        // mailboxUiStatus for why that order matters.
        const uiStatus = mailboxUiStatus(row.mailbox, syncStatus);
        return { ...row, uiStatus };
      }),
    [mailboxes],
  );
  // The Gmail reconnect fault alert moved to GlobalNotificationSounds, which
  // polls mailbox health for the whole session. An expired token used to be
  // silent unless this page happened to be open — which is exactly when nobody
  // was looking at it.
  const rows = useMemo(
    () =>
      candidateId
        ? allRows.filter(
            (row) => String(row.candidate.id) === String(candidateId),
          )
        : allRows,
    [allRows, candidateId],
  );
  const visibleRows = rows.filter((row) => {
    const needle = search.trim().toLowerCase();
    const matchesSearch =
      !needle ||
      `${row.candidate.name} ${row.candidate.phone || ""} ${row.mailbox.email_address}`
        .toLowerCase()
        .includes(needle);
    return matchesSearch;
  });
  const activeMailboxCount = rows.filter((row) =>
    ["CONNECTED", "SYNC_QUEUED", "SYNCING"].includes(row.uiStatus),
  ).length;
  // The sidebar is told about every mailbox, not just the candidate being
  // viewed, and is told on each load so reconnecting an account clears the
  // badge with the row rather than on the sidebar's own next poll.
  const globalReconnectRequired = allRows.filter(
    (row) => row.uiStatus === "RECONNECT_REQUIRED",
  ).length;
  // The tab count is the worklist's own total -- already broken plus about to
  // break -- so the number on the tab is the number of rows behind it.
  const reconnectWorklistTotal = useMemo(
    () => reconnectWorklist(
      allRows.map((row) => ({ ...(row.mailbox || {}) })),
    ).total,
    [allRows],
  );
  useEffect(() => {
    publishGmailExpired(globalReconnectRequired);
  }, [globalReconnectRequired]);
  const pendingMailboxCandidates = useMemo(() => {
    const linkedCandidateIds = new Set(
      mailboxes.map((row) => String(row.candidate.id)),
    );
    return candidates.filter((candidate) => {
      const serviceType = String(
        candidate.service_type || "profile_service",
      ).toLowerCase();
      return (
        serviceType === "profile_service" &&
        String(candidate.stage || "").toLowerCase() === "in_progress" &&
        !linkedCandidateIds.has(String(candidate.id))
      );
    });
  }, [candidates, mailboxes]);
  const visiblePendingMailboxCandidates = pendingMailboxCandidates.filter(
    (candidate) => {
      const needle = search.trim().toLowerCase();
      return (
        !needle ||
        `${candidate.name || ""} ${candidate.phone || ""} ${
          candidate.technology || ""
        } ${candidate.designation || ""} ${candidate.email || ""}`
          .toLowerCase()
          .includes(needle)
      );
    },
  );
  const availableMailboxCandidates = candidates;
  const filterReset = useFilterReset([
    { value: candidateId, initial: "", set: setCandidateId },
    { value: search, initial: "", set: setSearch },
  ]);
  // Phones: the header's search action (SearchAction) is this list's search,
  // so the toolbar draws no box of its own there.
  useMobilePage({
    search: {
      value: search,
      onChange: setSearch,
      placeholder: "Search name or Gmail",
      label: "Search candidate or Gmail account",
    },
  });
  const phone = useMediaQuery(PHONE_QUERY);
  return (
    // A div, not <main>: the shell's body is the page's one main landmark.
    <div className="sot-page sot-mailboxes-page">
      {/* The page is named once, in the shell header ("AI Mail Review"); this
          row holds only the page's controls. */}
      <header className="sot-header">
        <div className="sot-header-actions">
          <label className="sot-global-candidate-filter">
            <select
              aria-label="Global candidate filter"
              value={candidateId}
              onChange={(event) => setCandidateId(event.target.value)}
            >
              <option value="">All candidates</option>
              {candidates.map((candidate) => (
                <option key={candidate.id} value={candidate.id}>
                  {candidate.name}
                </option>
              ))}
            </select>
          </label>
          <ResetFilters filters={filterReset} className="sot-reset" />
          <button
            type="button"
            className="sot-manage-ai-controls"
            onClick={() => window.dispatchEvent(new CustomEvent("teleautomation:navigate", { detail: { view: "ai-controls" } }))}
          >
            Manage AI Controls
          </button>
          <span>
            Last updated: {updatedAt
              ? formatTime(updatedAt)
              : <InlineLoader label="Loading data…" />}
          </span>
          <button
            onClick={() => {
              load({ showLoader: true });
            }}
            disabled={busy || loading}
          >
            <ButtonContent loading={loading} loadingLabel="Refreshing">
              ↻ Refresh
            </ButtonContent>
          </button>
        </div>
      </header>
      {loading && (
        <div className="sot-page-loader">
          <OverlayLoader label="Loading candidate mailboxes…" />
        </div>
      )}
      {message && <div className="sot-alert" role="alert">{message}</div>}
      {notice && (
        <div className="sot-notice" role="status">
          <span aria-hidden="true">✓</span>
          {notice}
        </div>
      )}
      {/* Companies Mail Alerts did not merge into an employment process
          because no mail states the tie: a person decides here. Renders
          nothing while none are waiting and none were answered. */}
      <EmploymentRelationshipsReview />
          <section className="sot-content-card sot-mailbox-overview">
            {/* Search and Add Gmail used to sit here, a full row above the
                four metric cards, which pushed the list they act on further
                down the page. They now sit in the toolbar directly above the
                table -- next to what they filter and add to. */}
            <div className="sot-overview-head">
              <div>
                <h2>Candidate Gmail</h2>
              </div>
            </div>
            {/* One row, and every count on it exactly once. The three
                filters carried the same numbers as the chips beside them
                -- Total Mailboxes was Linked, Monitoring Active was the
                note inside it, Pending Gmail was itself -- so the chips
                went and the tabs kept the counts. Active stays as a
                reading, outside the tablist because it filters nothing. */}
            <div className="sot-mailbox-toolbar">
            {/* Tabs and the controls that act on the list, on one row directly
                above it. The tablist stays its own element: search and a button
                are not tabs and must not sit inside it. */}
            <div className="sot-list-toolbar">
              <div
                className="sot-mailbox-view-tabs"
                role="tablist" onKeyDown={handleTabListKeys}
                aria-label="Mailbox list"
              >
                <button
                  type="button"
                  role="tab"
                  aria-selected={mailboxListMode === "linked"} tabIndex={(mailboxListMode === "linked") ? 0 : -1}
                  className={mailboxListMode === "linked" ? "active" : ""}
                  onClick={() => setMailboxListMode("linked")}
                >
                  <i aria-hidden="true">&#9993;</i> Linked <span>{rows.length}</span>
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={mailboxListMode === "pending"} tabIndex={(mailboxListMode === "pending") ? 0 : -1}
                  className={mailboxListMode === "pending" ? "active" : ""}
                  onClick={() => setMailboxListMode("pending")}
                >
                  <i aria-hidden="true">!</i> Pending Gmail <span>{pendingMailboxCandidates.length}</span>
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={mailboxListMode === "reconnect"} tabIndex={(mailboxListMode === "reconnect") ? 0 : -1}
                  className={mailboxListMode === "reconnect" ? "active" : ""}
                  onClick={() => setMailboxListMode("reconnect")}
                >
                  <i aria-hidden="true">&#8635;</i> Reconnect <span>{reconnectWorklistTotal}</span>
                </button>
              </div>
              {/* A reading, not a filter: there is no Active list to show,
                  so it is a <p> rather than a fourth tab that would do
                  nothing when pressed. */}
              <p className="sot-mailbox-status">
                <i aria-hidden="true" />
                Active <span>{activeMailboxCount}</span>
              </p>
              <div className="sot-list-toolbar-actions">
                {!phone && <SearchInput value={search} onChange={setSearch} />}
                <button
                  type="button"
                  className="sot-add-mailbox-button"
                  onClick={() => setShowAddMailbox((visible) => !visible)}
                  aria-expanded={showAddMailbox}
                >
                  {showAddMailbox ? "Cancel" : "+ Add Gmail"}
                </button>
              </div>
            </div>
            </div>
            {showAddMailbox && (
              <form
                className="sot-add-mailbox-form"
                onSubmit={connectNewMailbox}
              >
                <h3>Connect Gmail</h3>
                <label>
                  Candidate
                  <select
                    aria-label="Candidate Gmail owner"
                    value={newMailboxCandidateId}
                    onChange={(event) =>
                      selectNewMailboxCandidate(event.target.value)
                    }
                    required
                  >
                    <option value="">Select candidate</option>
                    {availableMailboxCandidates.map((candidate) => (
                      <option key={candidate.id} value={candidate.id}>
                        {candidate.name} · {candidate.phone || "no phone"}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Gmail address
                  <input
                    type="email"
                    value={newMailboxEmail}
                    onChange={(event) => setNewMailboxEmail(event.target.value)}
                    placeholder="candidate@gmail.com (or 2nd Gmail)"
                    autoComplete="email"
                    required
                  />
                </label>
                <button
                  type="submit"
                  className="sot-primary-button"
                  disabled={
                    busy || !newMailboxCandidateId || !newMailboxEmail.trim()
                  }
                >
                  {busy ? "Starting…" : "Connect Gmail"}
                </button>
              </form>
            )}
            {mailboxListMode === "reconnect" ? (
              <ReconnectWorklist
                rows={allRows}
                busy={busy}
                onAction={mailboxAction}
                automation={reconnectAutomation}
              />
            ) : mailboxListMode === "pending" ? (
              <PendingMailboxTable
                candidates={visiblePendingMailboxCandidates}
                busy={busy}
                onConnect={startPendingMailboxConnection}
              />
            ) : (
              <MailboxTable
                rows={visibleRows}
                busy={busy}
                onAction={mailboxAction}
              />
            )}
          </section>
    </div>
  );
}
