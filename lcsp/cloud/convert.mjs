// Converts one DWG or DXF with the LCSP Conversion API, waits for it and downloads the .lcsp.
//   node convert.mjs A-101.dwg
//   LCSP_API_KEY  the API key (lxd_cv_...) from your delivery page. Keep it on a server, never in a browser.
import { readFile, writeFile } from 'node:fs/promises'
import { basename } from 'node:path'
import { createHash } from 'node:crypto'

const api = 'https://app.luxdrive.cloud/api/v1/conversions'
const key = process.env.LCSP_API_KEY
const file = process.argv[2]
if (!key || !file) throw new Error('usage: LCSP_API_KEY=... node convert.mjs <drawing.dwg>')
const auth = { Authorization: `Bearer ${key}` }

async function problem(response) {
  const body = await response.json().catch(() => ({}))
  return new Error(`${response.status} ${body.code ?? ''}: ${body.detail ?? body.title ?? response.statusText}`)
}

// 1. Upload. The Idempotency-Key makes a retry after a timeout return the same conversion instead of a second one.
const bytes = await readFile(file)
const form = new FormData()
form.append('file', new Blob([bytes]), basename(file))
const idempotencyKey = createHash('sha256').update(bytes).digest('hex').slice(0, 64)
let response = await fetch(api, { method: 'POST', headers: { ...auth, 'Idempotency-Key': idempotencyKey }, body: form })
if (!response.ok) throw await problem(response)
let conversion = await response.json()
console.log(`conversion ${conversion.id}: ${conversion.state}`)

// 2. Wait, no faster than Retry-After.
while (conversion.state === 'pending' || conversion.state === 'running') {
  const wait = Number(response.headers.get('Retry-After') ?? 5)
  await new Promise((resolve) => setTimeout(resolve, wait * 1000))
  response = await fetch(`${api}/${conversion.id}`, { headers: auth })
  if (!response.ok) throw await problem(response)
  conversion = await response.json()
  console.log(`  ${conversion.state}${conversion.progressPct != null ? ` ${conversion.progressPct}%` : ''}`)
}
if (conversion.state !== 'ready') {
  throw new Error(`not converted: ${conversion.state} ${conversion.errorClass ?? conversion.skipReason ?? ''}`)
}

// 3. Download. Store it yourself and serve it with Range support; then you may delete the conversion.
response = await fetch(`${api}/${conversion.id}/lcsp`, { headers: auth })
if (!response.ok) throw await problem(response)
const out = file.replace(/\.(dwg|dxf)$/i, '') + '.lcsp'
await writeFile(out, Buffer.from(await response.arrayBuffer()))
console.log(`${out}: ${conversion.lcsp.layoutCount} layouts, ${conversion.lcsp.layerCount} layers`)
