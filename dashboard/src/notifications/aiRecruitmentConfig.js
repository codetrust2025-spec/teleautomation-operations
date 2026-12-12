import { API } from '../config.js'

let inflight = null

/**
 * The AI recruitment config, one request at a time for the whole tab
 * (Phase 2, F8). The mail event stream and the Gmail health check both read
 * it as the app starts and each sent its own request, on every page. A read
 * already on its way is shared; once it is back the next caller asks again,
 * so nothing here is ever older than the request it came from. Resolves to
 * null when the config cannot be read.
 */
export function readAiRecruitmentConfig() {
  if (inflight) return inflight
  const request = fetch(`${API}/api/ai-recruitment/config`, { credentials: 'include' })
    .then(response => (response.ok ? response.json() : null))
    .catch(() => null)
  inflight = request
  request.then(() => { if (inflight === request) inflight = null })
  return request
}
