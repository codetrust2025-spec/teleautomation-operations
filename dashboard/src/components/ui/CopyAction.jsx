import React, { useEffect, useRef, useState } from 'react'
import { Icon } from './Icon.jsx'
import { copyToClipboard } from '../../utils/copyToClipboard.js'
import './commonActions.css'

const SHOWN_MS = 1600

/**
 * The common copy action: copies `text` (or what `getText()` resolves to, for
 * values fetched only when asked for) and says "Copied" for a moment. The
 * timer goes with the button, so it never fires after the page has moved on.
 *
 *   subject   what is copied, for the name: "Copy the URL of Docs"
 *   label     the visible text ('Copy'); `iconOnly` shows the icon alone
 *   copy      the copier (default copyToClipboard); returns true when it copied
 *   onResult  (ok) after each attempt, for a page that reports it elsewhere
 */
export function CopyAction({
  text,
  getText,
  subject,
  label = 'Copy',
  copiedLabel = 'Copied',
  iconOnly = false,
  iconSize = 14,
  copy = copyToClipboard,
  onResult,
  onError,
  onStart,
  className = '',
  copiedClassName = '',
  title,
  copiedTitle,
  ...props
}) {
  const [copied, setCopied] = useState(false)
  const timer = useRef(null)
  useEffect(() => () => window.clearTimeout(timer.current), [])

  const run = async () => {
    let ok = false
    onStart?.()
    try {
      ok = getText ? Boolean(await copy(await getText())) : Boolean(await copy(text))
    } catch (err) {
      ok = false
      onError?.(err)
    }
    window.clearTimeout(timer.current)
    setCopied(ok)
    if (ok) timer.current = window.setTimeout(() => setCopied(false), SHOWN_MS)
    onResult?.(ok)
  }

  const name = subject ? `${copied ? copiedLabel : label} ${subject}` : undefined
  return (
    <button
      type="button"
      className={['ui-copy-action', copied ? 'ui-copy-action--copied' : '', className, copied ? copiedClassName : ''].filter(Boolean).join(' ')}
      onClick={run}
      aria-label={iconOnly || name ? (name || (copied ? copiedLabel : label)) : undefined}
      title={copied ? (copiedTitle ?? title ?? (iconOnly ? copiedLabel : undefined)) : (title ?? (iconOnly ? label : undefined))}
      data-copied={copied ? 'true' : undefined}
      {...props}
    >
      <Icon name={copied ? 'check' : 'copy'} size={iconSize} />
      {!iconOnly && <span>{copied ? copiedLabel : label}</span>}
    </button>
  )
}

export default CopyAction
