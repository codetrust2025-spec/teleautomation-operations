import React, { useState } from 'react'

const API_BASE =
  typeof window !== 'undefined' && window.location.port === '3000'
    ? ''
    : typeof window !== 'undefined'
      ? window.location.origin
      : ''

export const DAYBREAK_WINDOW = 'daybreak-from-operations'

/**
 * Open Daybreak already signed in, for the Operations administrator (15 Dec
 * 2026). Operations gives a one-time code (60 s, one use) and this posts it to
 * Daybreak, which checks it with Operations, server to server, before it signs
 * anyone in. The code travels in a form body, never in a URL. Daybreak's own
 * password sign-in is unchanged. Rendered only for the Operations
 * administrator (role "admin"); Operations refuses anyone else as well.
 */
export function OpenDaybreakAction({ className = 'cand-btn' }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const open = async () => {
    setError('')
    setBusy(true)
    // Opened inside the click, so a popup blocker lets it through; it is
    // filled once the code arrives.
    const win = window.open('', DAYBREAK_WINDOW)
    try {
      const res = await fetch(`${API_BASE}/api/integrations/daybreak/sso/start`, { method: 'POST', credentials: 'include' })
      const data = await res.json().catch(() => ({}))
      if (!res.ok || data.status !== 'ok' || !/^https:\/\//.test(String(data.action || ''))) {
        throw new Error(data.detail || 'Daybreak could not be opened. Try again.')
      }
      if (win) { try { win.opener = null } catch { /* cross-origin already */ } }
      const form = document.createElement('form')
      form.method = 'POST'
      form.action = data.action
      form.target = win ? DAYBREAK_WINDOW : '_self'
      form.style.display = 'none'
      const input = document.createElement('input')
      input.type = 'hidden'
      input.name = 'code'
      input.value = data.code
      form.appendChild(input)
      document.body.appendChild(form)
      form.submit()
      form.remove()
    } catch (err) {
      if (win) win.close()
      setError(err.message || 'Daybreak could not be opened. Try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <span className="dr-open-daybreak">
      <button type="button" className={className} onClick={open} disabled={busy} aria-busy={busy || undefined}>
        {busy ? 'Opening Daybreak…' : 'Open Daybreak'}
      </button>
      {error && <span className="dr-error" role="alert">{error}</span>}
    </span>
  )
}
