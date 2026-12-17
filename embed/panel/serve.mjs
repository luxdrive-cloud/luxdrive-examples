// Dev server for the sample panel: serves public/, the @luxdrive/embed module and the panel's config.
// `npm install` once (it installs @luxdrive/embed from the package file), then `node serve.mjs` with LUXDRIVE_ORIGIN
// (and LUXDRIVE_CLIENT_ID for standalone use) set.
import { createServer } from 'node:http'
import { readFile } from 'node:fs/promises'
import { extname, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = fileURLToPath(new URL('.', import.meta.url))
const publicDir = resolve(here, 'public')
const embedModule = resolve(here, 'node_modules/@luxdrive/embed/dist/index.js')
const port = Number(process.env.PORT ?? 5310)
const clientId = process.env.LUXDRIVE_CLIENT_ID ?? ''

let luxdriveOrigin
try {
  luxdriveOrigin = new URL(process.env.LUXDRIVE_ORIGIN ?? '').origin
} catch {
  console.error('Set LUXDRIVE_ORIGIN to the LUXDrive origin, e.g. LUXDRIVE_ORIGIN=https://drive.example.com')
  process.exit(1)
}

const TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
}

// Only LUXDrive may frame the panel; the page talks to itself and to the LUXDrive API, and frames LUXDrive viewers.
const CSP = [
  "default-src 'self'",
  `connect-src 'self' ${luxdriveOrigin}`,
  `frame-src ${luxdriveOrigin}`,
  "img-src 'self' data:",
  `frame-ancestors ${luxdriveOrigin}`,
].join('; ')

function send(res, status, type, body) {
  res.writeHead(status, { 'Content-Type': type, 'Cache-Control': 'no-store', 'Content-Security-Policy': CSP })
  res.end(body)
}

createServer(async (req, res) => {
  const path = new URL(req.url ?? '/', 'http://localhost').pathname
  if (path === '/config.json') {
    return send(res, 200, TYPES['.json'], JSON.stringify({ luxdriveOrigin, clientId }))
  }

  const file = path === '/vendor/embed.js' ? embedModule : resolve(publicDir, `.${path === '/' ? '/index.html' : path}`)
  if (file !== embedModule && !file.startsWith(publicDir + sep)) return send(res, 404, 'text/plain', 'Not found')
  try {
    send(res, 200, TYPES[extname(file)] ?? 'application/octet-stream', await readFile(file))
  } catch {
    send(res, 404, 'text/plain', file === embedModule ? 'Run npm install first (it installs @luxdrive/embed).' : 'Not found')
  }
}).listen(port, 'localhost', () => {
  console.log(`Panel sample on http://localhost:${port}/  (LUXDrive: ${luxdriveOrigin})`)
  console.log(`Register  Panel URL     http://localhost:${port}/`)
  console.log(`          Redirect URI  http://localhost:${port}/callback.html`)
})
