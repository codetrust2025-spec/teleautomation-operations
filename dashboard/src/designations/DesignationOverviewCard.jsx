import React, { useEffect, useState } from 'react'
import { cleanDesignation, fetchDesignationSummary } from './designationsApi.js'
import './designations.css'

/**
 * Candidates Overview: unique people under each designation, by its clean
 * name. People are counted once across their records; verification status is
 * the administrators' review (Review designations), not shown here.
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
          <ul className="desig-overview__list">
            {summary.by_designation.slice(0, 8).map((d) => (
              <li key={d.id} className="desig-overview__row">
                <span>{cleanDesignation(d.label)}</span>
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
