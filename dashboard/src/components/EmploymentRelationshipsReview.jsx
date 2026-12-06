import React, { useCallback, useEffect, useState } from "react";
import { API } from "../config.js";

// AI Mail Review: "Is this company part of that employment process?"
//
// Mail Alerts groups a candidate's companies into one employment process --
// payroll employer, client, recruitment agency, background-check vendor --
// only on evidence the mail itself carries (core/employment_process.py). When
// the mail only suggests a tie (it names the other company without saying how
// they are related, or it arrived while that process was at offer stage), the
// company is shown as an unverified association and is not merged. This is
// where a person decides. The answer is recorded with an audit entry; no
// alert, company name or classification changes, and answering again
// replaces it.

const call = async (path, options = {}) => {
  const response = await fetch(`${API}${path}`, {
    credentials: "include",
    cache: options.method ? undefined : "no-store",
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || body.message || "Request failed");
  return body;
};

const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

export const joiningText = (value) => {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value || ""));
  if (!match) return "";
  const date = new Date(Date.UTC(+match[1], +match[2] - 1, +match[3]));
  return date.toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
};

const when = (value) => {
  const date = value ? new Date(value) : null;
  return date && !Number.isNaN(date.getTime())
    ? date.toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })
    : "";
};

function PendingRelationship({ item, busy, onDecide }) {
  const joining = joiningText(item.joining_date);
  const company = item.company_name || "Company not identified";
  return <li className="sot-relations-item">
    <div className="sot-relations-question">
      <span className="sot-relations-candidate">{item.candidate_name || item.candidate_email || "Candidate"}</span>
      <p>
        Is <strong>{company}</strong> ({plural(item.mails, "email")}) part of the employment process{" "}
        <strong>{item.process_label || item.process_name}</strong> ({plural(item.process_mails, "email")}
        {joining ? `, joining ${joining}` : ""})?
      </p>
    </div>
    {item.evidence?.length > 0 && <ul className="sot-relations-evidence" aria-label="What suggests it">
      {item.evidence.map((line) => <li key={line}>{line}</li>)}
    </ul>}
    <div className="sot-relations-actions">
      <button type="button" className="sot-relations-merge" disabled={busy}
        onClick={() => onDecide("merge")}>Same process — merge</button>
      <button type="button" className="sot-relations-separate" disabled={busy}
        onClick={() => onDecide("separate")}>Different opportunity — keep separate</button>
    </div>
  </li>;
}

export function EmploymentRelationshipsReview() {
  const [data, setData] = useState({ pending: [], decided: [] });
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const body = await call("/api/mail-monitoring/relationships");
      setData({ pending: body.pending || [], decided: body.decided || [] });
      setError("");
    } catch (exc) {
      setError(exc.message || "Could not load the relationships to review.");
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const decide = async (pair, decision) => {
    const id = `${pair.person_id}|${pair.member_key}|${pair.other_key}`;
    setBusy(id);
    setError("");
    try {
      await call("/api/mail-monitoring/relationships/decision", {
        method: "POST",
        body: JSON.stringify({ person_id: pair.person_id, member_key: pair.member_key, other_key: pair.other_key, decision }),
      });
      await load();
    } catch (exc) {
      setError(exc.message || "The answer was not recorded.");
    } finally {
      setBusy("");
    }
  };

  const { pending } = data;
  // The latest answer for a pair decides; older ones are its history and are
  // not offered again (the list arrives newest first).
  const seen = new Set();
  const decided = data.decided.filter((row) => {
    const pair = `${row.person_id}|${[row.member_key, row.other_key].sort().join("|")}`;
    if (seen.has(pair)) return false;
    seen.add(pair);
    return true;
  });
  if (!loaded || (!pending.length && !decided.length && !error)) return null;
  return <section className="sot-content-card sot-relations" aria-label="Employment relationships to verify">
    <header className="sot-relations-head">
      <h2>Employment relationships to verify</h2>
      <span className="sot-relations-count">{pending.length ? `${plural(pending.length, "company", "companies")} waiting` : "None waiting"}</span>
    </header>
    <p className="sot-relations-note">
      These companies were not merged into a candidate's employment process because no email states how they are related.
      Your answer regroups Mail Alerts, its counts and downloads; emails are not changed.
    </p>
    {error && <p className="sot-relations-error" role="alert">{error}</p>}
    {pending.length > 0 && <ul className="sot-relations-list">
      {pending.map((item) => {
        const pair = { ...item, member_key: item.company_key, other_key: item.process_key };
        return <PendingRelationship key={`${item.person_id}|${item.company_key}`} item={item}
          busy={busy === `${item.person_id}|${item.company_key}|${item.process_key}`}
          onDecide={(decision) => decide(pair, decision)} />;
      })}
    </ul>}
    {decided.length > 0 && <details className="sot-relations-decided">
      <summary>Recent answers ({decided.length})</summary>
      <ul>
        {decided.map((row) => <li key={row.id}>
          <span>
            {row.candidate_name ? `${row.candidate_name}: ` : ""}
            <strong>{row.member_name}</strong> {row.decision === "merge" ? "merged into" : "kept separate from"}{" "}
            <strong>{row.other_name}</strong>
            {row.decided_by ? ` — ${row.decided_by}` : ""}{row.decided_at ? `, ${when(row.decided_at)}` : ""}
          </span>
          <button type="button" className="sot-relations-change"
            disabled={busy === `${row.person_id}|${row.member_key}|${row.other_key}`}
            onClick={() => decide(row, row.decision === "merge" ? "separate" : "merge")}>
            {row.decision === "merge" ? "Undo: keep separate" : "Undo: merge"}
          </button>
        </li>)}
      </ul>
    </details>}
  </section>;
}

export default EmploymentRelationshipsReview;
