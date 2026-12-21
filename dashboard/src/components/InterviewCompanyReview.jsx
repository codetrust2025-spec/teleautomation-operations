import React, { useCallback, useEffect, useState } from "react";
import { API } from "../config.js";
import { formatClockTime } from "../utils/istTime.js";
import { call, joiningText, plural, when } from "./EmploymentRelationshipsReview.jsx";

// AI Mail Review: "Which company is this interview with?"
//
// An interview whose mail does not prove its company is booked without one,
// and Daily Ops shows "Company not specified". Each such booking waits here
// with the mail behind it and why it settles nothing
// (core/interview_company_review.py); a person names the company. Only that
// one field is written, only while it is empty, and the answer can be undone.

// More would push the page's mailbox list out of sight.
const SHOWN = 3;

function WaitingInterview({ item, busy, onRecord }) {
  const [company, setCompany] = useState("");
  const { email } = item;
  const who = item.candidate_name || "Candidate";
  return <li className="sot-relations-item">
    <div className="sot-relations-question">
      <span className="sot-relations-candidate">
        {[who, joiningText(item.date), item.time && formatClockTime(item.time), item.round].filter(Boolean).join(" · ")}
      </span>
      {email && <p>
        <strong>{email.subject || email.calendar_title || "No subject"}</strong>{" "}
        from {[email.sender_name, email.sender_email && `<${email.sender_email}>`].filter(Boolean).join(" ") || "an unknown sender"}
      </p>}
    </div>
    <ul className="sot-relations-evidence" aria-label="What is known">
      {item.stored && <li>Booked with “{item.stored}”, {item.stored_is === "a recruiting agency" ? "a recruiting agency" : "which is not a company"}</li>}
      <li>{item.proposed ? `The evidence names ${item.proposed} (${item.source})` : item.reason}</li>
    </ul>
    {item.screenshot && <a className="sot-company-link" href={`${API}${item.screenshot}`} target="_blank" rel="noreferrer">Booking screenshot</a>}
    <form className="sot-company-form sot-relations-actions" onSubmit={(event) => { event.preventDefault(); onRecord(company); }}>
      {item.proposed && <button type="button" className="sot-relations-merge" disabled={busy}
        onClick={() => onRecord(item.proposed, item.source)}>Record {item.proposed}</button>}
      {item.suggestions.map((name) => <button type="button" key={name} disabled={busy}
        onClick={() => setCompany(name)}>{name}</button>)}
      <input type="text" value={company} maxLength={120} placeholder="Hiring company" autoComplete="off"
        aria-label={`Hiring company for ${who}`} onChange={(event) => setCompany(event.target.value)} />
      <button type="submit" className="sot-relations-separate" disabled={busy || !company.trim()}>Record</button>
    </form>
  </li>;
}

export function InterviewCompanyReview() {
  const [data, setData] = useState({ pending: [], recorded: [] });
  const [all, setAll] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const body = await call("/api/mail-monitoring/company-review");
      setData({ pending: body.pending || [], recorded: body.recorded || [] });
      setError("");
    } catch (exc) {
      setError(exc.message || "Could not load the interviews without a company.");
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const send = async (bookingId, url, body = {}) => {
    setBusy(bookingId);
    try {
      await call(url, { method: "POST", body: JSON.stringify(body) });
      await load();
    } catch (exc) {
      setError(exc.message || "The company was not recorded.");
    } finally {
      setBusy("");
    }
  };

  const { pending, recorded } = data;
  if (!pending.length && !recorded.length && !error) return null;
  // Answerable first: a booking with neither its mail nor its screenshot left
  // can only be named by someone who remembers it.
  const answerable = pending.filter((item) => item.email || item.screenshot || item.proposed);
  const unsupported = pending.filter((item) => !answerable.includes(item));
  const row = (item) => <WaitingInterview key={item.booking_id} item={item} busy={busy === item.booking_id}
    onRecord={(company, source) => send(item.booking_id,
      `/api/mail-monitoring/company-review/${item.booking_id}`, { company, evidence: source || "" })} />;
  return <section className="sot-content-card sot-relations" aria-label="Interviews without a hiring company">
    <header className="sot-relations-head">
      <h2>Interviews without a hiring company</h2>
      <span className="sot-relations-count">{pending.length ? `${plural(pending.length, "interview")} waiting` : "None waiting"}</span>
    </header>
    {error && <p className="sot-relations-error" role="alert">{error}</p>}
    {answerable.length > 0 && <ul className="sot-relations-list">
      {(all ? answerable : answerable.slice(0, SHOWN)).map(row)}
    </ul>}
    {!all && answerable.length > SHOWN && <button type="button" className="sot-relations-change" onClick={() => setAll(true)}>
      Show all {answerable.length}
    </button>}
    {unsupported.length > 0 && <details className="sot-company-unsupported">
      <summary>No email or screenshot left ({unsupported.length})</summary>
      <ul className="sot-relations-list">{unsupported.map(row)}</ul>
    </details>}
    {recorded.length > 0 && <details className="sot-relations-decided">
      <summary>Recent answers ({recorded.length})</summary>
      <ul>
        {recorded.map((item) => <li key={item.booking_id}>
          <span>
            {item.candidate_name}, {joiningText(item.date)}: <strong>{item.company}</strong>
            {item.recorded_by ? ` — ${item.recorded_by}` : ""}{item.recorded_at ? `, ${when(item.recorded_at)}` : ""}
          </span>
          {item.can_undo && <button type="button" className="sot-relations-change" disabled={busy === item.booking_id}
            aria-label={`Undo ${item.company} for ${item.candidate_name}`}
            onClick={() => send(item.booking_id, `/api/mail-monitoring/company-review/${item.booking_id}/undo`)}>Undo</button>}
        </li>)}
      </ul>
    </details>}
  </section>;
}

export default InterviewCompanyReview;
