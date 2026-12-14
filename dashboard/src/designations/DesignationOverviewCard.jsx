import React, { useEffect, useState } from 'react'
import { STATUS_ORDER, fetchDesignationSummary, statusLabel } from './designationsApi.js'
import './designations.css'

/**
 * Candidates Overview: records and unique people under each designation, and
 * how many are verified. People are counted once across their records.
 */
export function DesignationOverviewCard({ month = 'all', reference = 'all', onReview }) {
  const [summary, setSummary] = useState(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let live = true
    fetchDesignationSummary({ month, reference })
      .then((data) => live && setSummary(Array.isArray(data?.by_designation) ? data : null))
      .catch((e) => live && setError(String(e.message || e)))
    return () => { live = false }
  }, [month, reference])

  return (
    <div className="cand-stat-card cand-stat-card--list desig-overview" aria-label="Designations">
      <div className="cand-stat-label">
        Designations
        {summary && <span className="cand-stat-scope">{summary.people} people · {summary.records} records</span>}
      </div>
      {error && <p className="cand-stat-list-empty">{error}</p>}
      {summary && (
        <>
          <div className="desig-overview__statuses">
            {STATUS_ORDER.slice().reverse().map((s) => (
              <span key={s} className={`desig-badge desig-badge--${s}`}>
                <span className="desig-badge__dot" aria-hidden="true" />
                {statusLabel(s)}: {summary.people_by_status?.[s] ?? 0}
              </span>
            ))}
          </div>
          <ul className="desig-overview__list">
            {summary.by_designation.slice(0, 8).map((d) => (
              <li key={d.id} className="desig-overview__row">
                <span>{d.label}</span>
                <span className="desig-overview__value">{d.people}</span>
              </li>
            ))}
            {summary.by_designation.length === 0 && <li className="cand-stat-list-empty">No data yet.</li>}
          </ul>
          {onReview && (
            <button type="button" className="cand-btn cand-btn--ghost cand-btn--sm" onClick={onReview}>
              Review designations
            </button>
          )}
        </>
      )}
    </div>
  )
}
