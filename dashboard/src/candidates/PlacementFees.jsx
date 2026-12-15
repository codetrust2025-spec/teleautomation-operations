import { useCallback, useEffect, useState } from "react";
import "./CompanyExpenditure.css";
import "./PlacementFees.css";
import { formatINR } from "../utils/formatINR.js";

// Placement fee (owner, 4 Dec 2026): a hired profile-service candidate owes
// "% on CTC" of the offered yearly CTC, on top of the up-front service fee,
// as soon as the offer is confirmed (the candidate is Selected, or the offer is
// verified). The company's alone: no referrer share. Admin only -- the server
// refuses anyone else.

const STATUS_LABEL = {
  needs_ctc: "Needs CTC",
  due: "Due",
  part_paid: "Part paid",
  paid: "Paid",
};

export function formatRupees(value) {
  return formatINR(value);
}

function amountOrBlank(text) {
  const clean = String(text ?? "").replace(/[,₹\s]/g, "");
  return clean === "" ? "" : clean;
}

function FeeRow({ item, apiBase, onSaved }) {
  const [editing, setEditing] = useState(false);
  const [ctc, setCtc] = useState("");
  const [received, setReceived] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  function open() {
    setCtc(item.ctc_source === "admin" ? String(item.ctc) : "");
    setReceived(item.received ? String(item.received) : "");
    setError("");
    setEditing(true);
  }

  async function save() {
    const body = {};
    const nextCtc = amountOrBlank(ctc);
    const currentCtc = item.ctc_source === "admin" ? String(item.ctc) : "";
    if (nextCtc !== currentCtc) body.placement_ctc = nextCtc;
    const nextReceived = amountOrBlank(received);
    if (nextReceived !== (item.received ? String(item.received) : "")) {
      body.placement_fee_received = nextReceived === "" ? 0 : nextReceived;
    }
    if (Object.keys(body).length === 0) {
      setEditing(false);
      return;
    }
    setSaving(true);
    setError("");
    try {
      const res = await (
        await fetch(`${apiBase}/candidates/${encodeURIComponent(item.candidate_id)}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
          credentials: "include",
        })
      ).json();
      if (res.status !== "ok") throw new Error(res.message || "Save failed");
      setEditing(false);
      onSaved();
    } catch (failure) {
      setError(failure.message || "Save failed");
    } finally {
      setSaving(false);
    }
  }

  const SOURCE_NOTE = { admin: " (set by admin)", offer_unverified: " (offer letter, check it)" };
  const ctcText = item.ctc ? `${formatRupees(item.ctc)}${SOURCE_NOTE[item.ctc_source] || ""}` : "—";

  return (
    <>
      <tr data-testid={`placement-fee-${item.candidate_id}`}>
        <td>
          <div className="pf-name">{item.name || "—"}</div>
          <div className="pf-sub">{item.reference}</div>
        </td>
        <td>
          <div>{item.company || "—"}</div>
          <div className="pf-sub">{item.job_title}</div>
        </td>
        <td>{ctcText}</td>
        <td>{item.ctc_percentage}%</td>
        <td className="pf-num">{item.due ? formatRupees(item.due) : "—"}</td>
        <td className="pf-num">{formatRupees(item.received)}</td>
        <td className="pf-num pf-outstanding">{item.due ? formatRupees(item.outstanding) : "—"}</td>
        <td>
          <span className={`pf-status pf-status--${item.status}`}>{STATUS_LABEL[item.status] || item.status}</span>
        </td>
        <td>
          {!editing && (
            <button type="button" className="cand-btn cand-btn--ghost cand-btn--sm" onClick={open}>
              {item.status === "needs_ctc" ? "Enter CTC" : "Update"}
            </button>
          )}
        </td>
      </tr>
      {editing && (
        <tr className="pf-edit-row">
          <td colSpan={9}>
            <div className="pf-edit">
              <label className="cand-field">
                <span className="cand-field-label">Yearly CTC ₹ (blank = from the offer)</span>
                <input
                  className="cand-input"
                  inputMode="numeric"
                  value={ctc}
                  onChange={(ev) => setCtc(ev.target.value)}
                  placeholder={item.ctc && item.ctc_source !== "admin" ? String(item.ctc) : "e.g. 1200000"}
                  aria-label="Yearly CTC in rupees"
                />
              </label>
              <label className="cand-field">
                <span className="cand-field-label">Placement fee received ₹</span>
                <input
                  className="cand-input"
                  inputMode="numeric"
                  value={received}
                  onChange={(ev) => setReceived(ev.target.value)}
                  placeholder="0"
                  aria-label="Placement fee received in rupees"
                />
              </label>
              <div className="pf-edit-actions">
                <button type="button" className="cand-btn cand-btn--primary cand-btn--sm" onClick={save} disabled={saving}>
                  {saving ? "Saving…" : "Save"}
                </button>
                <button type="button" className="cand-btn cand-btn--ghost cand-btn--sm" onClick={() => setEditing(false)} disabled={saving}>
                  Cancel
                </button>
              </div>
              {error && <div className="cand-error" role="alert">{error}</div>}
            </div>
          </td>
        </tr>
      )}
    </>
  );
}

// Offers the mail pipeline detected for candidates not yet Selected. Selected
// releases the closure complimentary amounts and makes the fee due, so a
// person confirms it here unless the owner has turned on automatic selection.
function AwaitingSelection({ rows, apiBase, onSaved }) {
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  async function markSelected(row) {
    setBusy(row.candidate_id);
    setError("");
    try {
      const res = await (
        await fetch(`${apiBase}/candidates/${encodeURIComponent(row.candidate_id)}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ stage: "completed" }),
          credentials: "include",
        })
      ).json();
      if (res.status !== "ok") throw new Error(res.message || "Could not mark Selected");
      onSaved();
    } catch (failure) {
      setError(failure.message || "Could not mark Selected");
    } finally {
      setBusy("");
    }
  }

  return (
    <section className="pf-awaiting" aria-label="Offer detected, not Selected">
      <h4 className="compexp-section-title">Offer detected, not Selected yet ({rows.length})</h4>
      {error && <div className="cand-error" role="alert">{error}</div>}
      <ul className="pf-awaiting-list">
        {rows.map((row) => (
          <li key={row.candidate_id} data-testid={`awaiting-${row.candidate_id}`}>
            <span className="pf-name">{row.name || "—"}</span>
            <span className="pf-sub">
              {row.mail_status}
              {row.confidence != null ? ` · ${Math.round(Number(row.confidence) * 100)}%` : ""}
              {row.reference ? ` · ${row.reference}` : ""}
            </span>
            <button
              type="button"
              className="cand-btn cand-btn--primary cand-btn--sm"
              onClick={() => markSelected(row)}
              disabled={busy !== ""}
            >
              {busy === row.candidate_id ? "Saving…" : "Mark Selected"}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

export default function PlacementFees({ onClose, apiBase = "" }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await (
        await fetch(`${apiBase}/candidates/placement-fees`, { credentials: "include", cache: "no-store" })
      ).json();
      if (res.status !== "ok") throw new Error(res.message || res.detail || "Placement fees could not be read.");
      setData(res);
    } catch (failure) {
      setError(failure.message || "Placement fees could not be read.");
    } finally {
      setLoading(false);
    }
  }, [apiBase]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    const onKey = (ev) => { if (ev.key === "Escape") onClose?.(); };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  const totals = data?.totals;
  const items = data?.items || [];

  return (
    <div className="cand-modal-backdrop" onClick={(ev) => ev.target === ev.currentTarget && onClose?.()}>
      <div className="compexp-modal pf-modal" role="dialog" aria-label="Placement fees">
        <header className="compexp-header">
          <div className="compexp-header-left">
            <h3 className="compexp-title">Placement fees</h3>
            <p className="compexp-sub">% on CTC, due once a candidate is Selected or their offer is verified. No referrer share.</p>
          </div>
          <button type="button" className="cand-modal-close" onClick={onClose} aria-label="Close">×</button>
        </header>

        {totals && (
          <div className="compexp-summary">
            <div className="compexp-card compexp-card--revenue">
              <span className="compexp-card-label">Due</span>
              <span className="compexp-card-value">{formatRupees(totals.due)}</span>
              <span className="compexp-card-count">{totals.count} hired</span>
            </div>
            <div className="compexp-card compexp-card--profit">
              <span className="compexp-card-label">Received</span>
              <span className="compexp-card-value">{formatRupees(totals.received)}</span>
            </div>
            <div className="compexp-card compexp-card--grand">
              <span className="compexp-card-label">Outstanding</span>
              <span className="compexp-card-value">{formatRupees(totals.outstanding)}</span>
              {totals.needs_ctc > 0 && (
                <span className="compexp-card-count">{totals.needs_ctc} need a CTC</span>
              )}
            </div>
          </div>
        )}

        <div className="compexp-content">
          {error && <div className="cand-error" role="alert">{error}</div>}
          {loading && !data && <p className="compexp-empty">Loading…</p>}
          {data?.awaiting_selection?.length > 0 && (
            <AwaitingSelection rows={data.awaiting_selection} apiBase={apiBase} onSaved={load} />
          )}
          {data && items.length === 0 && (
            <p className="compexp-empty">No Selected profile-service candidates yet.</p>
          )}
          {items.length > 0 && (
            <div className="compexp-table-wrap">
              <table className="compexp-table pf-table">
                <thead>
                  <tr>
                    <th>Candidate</th>
                    <th>Company</th>
                    <th>Yearly CTC</th>
                    <th>%</th>
                    <th>Due</th>
                    <th>Received</th>
                    <th>Outstanding</th>
                    <th>Status</th>
                    <th aria-label="Actions" />
                  </tr>
                </thead>
                <tbody>
                  {items.map((item) => (
                    <FeeRow key={item.candidate_id} item={item} apiBase={apiBase} onSaved={load} />
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
