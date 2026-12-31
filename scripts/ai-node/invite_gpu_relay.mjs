// Loaded by the laptop's loopback Ollama context relay. Reuse its private
// inference tunnel and upstream. No extra listener or remote command inputs.
import { execFile } from 'node:child_process'
import { promisify } from 'node:util'

const run = promisify(execFile)
let pending
let last = 0

async function sample(port) {
  const response = await fetch('http://127.0.0.1:' + port + '/api/ps', {
    signal: AbortSignal.timeout(350), redirect: 'error',
  })
  if (!response.ok) return null
  const { models } = await response.json()
  const loaded = models.filter(m => m.size_vram > 0).map(m => m.name)
  if (!loaded.length) return null
  const { stdout } = await run('nvidia-smi', [
    '--query-gpu=utilization.gpu,memory.used,memory.total', '--format=csv,noheader,nounits',
  ], { timeout: 600, windowsHide: true, maxBuffer: 4096 })
  const line = stdout.trim()
  if (/[\r\n]/.test(line)) return null
  const [gpu, used, total] = line.split(',').map(s => s.trim())
  if (!/^\d+$/.test(gpu) || Number(gpu) > 100) return null
  const result = { percent: Number(gpu), models: loaded }
  if (/^\d+$/.test(used) && /^\d+$/.test(total) && Number(total) > 0 && Number(used) <= Number(total)) {
    result.vram_used_mib = Number(used)
    result.vram_total_mib = Number(total)
  }
  return result
}

export function inviteReading(req, res, port) {
  if (req.method !== 'GET' || req.url !== '/internal/invite-gpu') return false
  res.setHeader('Cache-Control', 'no-store')
  res.setHeader('Content-Type', 'application/json')
  if (req.socket.remoteAddress !== '127.0.0.1' || pending || Date.now() - last < 400) {
    res.end('null')
    return true
  }
  last = Date.now()
  pending = sample(port).catch(() => null).finally(() => { pending = undefined })
  pending.then(reading => { if (!res.destroyed) res.end(JSON.stringify(reading)) })
  return true
}
