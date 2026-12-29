import React, { useState } from 'react'
import { applyImport, previewImport } from './designationsApi.js'

function readText(file) {
  if (typeof file.text === 'function') return file.text()
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result || ''))
    reader.onerror = () => reject(reader.error || new Error('The file could not be read'))
    reader.readAsText(file)
  })
}

/**
 * An administrator's audit import: choose the reviewed seed file (record ids
 * and classifications, no personal details), see what it would change for
 * every record, then apply it. Nothing is written until Apply; a seed with
 * any problem is refused whole; a verified classification is never overwritten.
 */
export function DesignationImport({ onApplied }) {
  const [seed, setSeed] = useState(null)
  const [preview, setPreview] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [done, setDone] = useState('')

  async function choose(event) {
    const file = event.target.files?.[0]
    setPreview(null)
    setDone('')
    setError('')
    if (!file) return
    try {
      const parsed = JSON.parse(await readText(file))
      setSeed(parsed)
      setBusy(true)
      setPreview(await previewImport(parsed))
    } catch (e) {
      setSeed(null)
      setError(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  async function apply() {
    if (!seed || !preview || preview.problems?.length) return
    const creating = (preview.actions?.create || 0) + (preview.actions?.update || 0)
    if (!window.confirm(`Record ${creating} classification(s)? Candidate records, bookings and payments are not changed.`)) return
    setBusy(true)
    setError('')
    try {
      const result = await applyImport(seed)
      setDone(`Applied ${result.applied} classification(s).`)
      setPreview(null)
      setSeed(null)
      onApplied?.()
    } catch (e) {
      setError(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  const actions = preview?.actions || {}
  return (
    <details className="desig-import">
      <summary>Import a reviewed audit</summary>
      <label className="desig-editor__hint">
        Seed file (JSON)
        <input type="file" accept="application/json,.json" onChange={choose} aria-label="Audit seed file" disabled={busy} />
      </label>
      {busy && <p className="desig-editor__hint">Working…</p>}
      {error && <p className="desig-editor__error" role="alert">{error}</p>}
      {done && <p className="desig-editor__ok" role="status">{done}</p>}
      {preview && (
        <div className="desig-import__preview" aria-label="Import preview">
          <p>
            {preview.accounted_for} of {preview.records} records accounted for · {preview.proposed} in the import
          </p>
          <p>
            Create {actions.create || 0} · Update {actions.update || 0} · Unchanged {actions.unchanged || 0}
            {' · '}Conflicts (kept as verified) {actions.conflict || 0}
          </p>
          {preview.problems?.length > 0 && (
            <ul className="desig-editor__error">
              {preview.problems.map((p, i) => (
                <li key={i}>Entry {p.entry}{p.candidate_id ? ` (${p.candidate_id})` : ''}: {p.problem}</li>
              ))}
            </ul>
          )}
          <button
            type="button"
            className="cand-btn cand-btn--primary cand-btn--sm"
            onClick={apply}
            disabled={busy || Boolean(preview.problems?.length) || !((actions.create || 0) + (actions.update || 0))}
          >
            Apply import
          </button>
        </div>
      )}
    </details>
  )
}
