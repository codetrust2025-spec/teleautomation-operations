import http from 'node:http'
import { inviteReading } from './invite_gpu_relay.mjs'

// Keep Ollama requests and responses streaming, including cancellations.
const server = http.createServer((req, res) => {
  if (inviteReading(req, res, 11434)) return
  const upstream = http.request({
    host: '127.0.0.1', port: 11434, method: req.method, path: req.url,
    headers: req.headers, agent: false,
  }, response => {
    res.writeHead(response.statusCode, response.headers)
    response.on('error', () => res.destroy())
    response.pipe(res)
  })
  upstream.on('error', () => {
    if (res.headersSent) res.destroy()
    else { res.writeHead(502); res.end() }
  })
  req.on('error', () => upstream.destroy())
  res.on('close', () => upstream.destroy())
  req.pipe(upstream)
})
server.listen(11438, '127.0.0.1')
