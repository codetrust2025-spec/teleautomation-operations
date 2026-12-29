import React from 'react'
import './commonActions.css'

/**
 * A stored file's actions, the same everywhere: View (a new tab, or the
 * page's own viewer when `onView` is given), Download (the file under its
 * uploaded name) and, for a viewer, Open original.
 *
 *   subject       what the file is, for the names: "resume Asha.pdf"
 *   viewUrl / onView, downloadUrl + downloadName, openUrl
 *   classes       { view, download, open } extra classes per action
 */
export function FileActions({
  subject = 'file',
  viewUrl,
  onView,
  viewLabel,
  downloadUrl,
  downloadName,
  downloadLabel,
  openUrl,
  size = 'xs',
  classes = {},
  className = '',
}) {
  const base = ['cand-btn', 'cand-btn--ghost', size ? `cand-btn--${size}` : ''].filter(Boolean).join(' ')
  const cls = extra => [base, 'ui-file-action', extra].filter(Boolean).join(' ')
  const view = onView
    ? <button type="button" className={cls(classes.view)} onClick={onView} aria-label={viewLabel || `View ${subject}`}>View</button>
    : viewUrl
      ? <a className={cls(classes.view)} href={viewUrl} target="_blank" rel="noopener noreferrer" aria-label={viewLabel || `View ${subject}`}>View</a>
      : null
  return (
    <span className={['ui-file-actions', className].filter(Boolean).join(' ')}>
      {view}
      {downloadUrl && (
        <a className={cls(classes.download)} href={downloadUrl} download={downloadName || true} aria-label={downloadLabel || `Download ${subject}`}>Download</a>
      )}
      {openUrl && (
        <a className={classes.open || 'ui-file-action ui-file-action--link'} href={openUrl} target="_blank" rel="noopener noreferrer">Open original</a>
      )}
    </span>
  )
}

/** A file's actions spread as siblings (for a cell whose layout places each). */
export default FileActions
