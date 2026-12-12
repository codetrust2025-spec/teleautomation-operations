import { API } from '../config.js'

let inflight = null

/**
 * The AI recruitment config, one request at a time for the whole tab
 * (Phase 2, F8). The mail event stream and the Gmail health check both read
 * it as the app starts and each sent its own request, on every page. A read
 * already on its way is shared; once it is back the next caller asks again,
 * so nothing here is ever older than the request it came from.
 *
 * Both readers below share the one request; they differ only in what a failure
 * looks like to the caller.
 */
function shared() {
  if (inflight) return inflight
  const request = fetch(`${API}/api/ai-recruitment/config`, { credentials: 'include' })
    .then(async response => ({ ok: response.ok, status: response.status, body: await response.json().catch(() => ({})) }))
  inflight = request
  const clear = () => { if (inflight === request) inflight = null }
  request.then(clear, clear)
  return request
}

/** The config, or null when it cannot be read. Never rejects. */
export function readAiRecruitmentConfig() {
  return shared().then(result => (result.ok ? result.body : null), () => null)
}

/**
 * The config, rejecting with the server's message when it cannot be read: what
 * AI Controls shows in place of the panel. AI Controls used to send its own
 * request beside the startup read (Phase 3).
 */
export function readAiRecruitmentConfigOrThrow() {
  return shared().then(({ ok, status, body }) => {
    if (ok) return body
    throw new Error(typeof body?.detail === 'string' ? body.detail : body?.message || `Request failed (${status})`)
  })
}
