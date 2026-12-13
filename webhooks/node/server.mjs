// Receives LUXDrive webhook deliveries on POST /luxdrive and verifies each one before trusting it.
//   LUXDRIVE_WEBHOOK_SECRET  the secret shown once when the subscription was created
//   PORT                     default 8787
import { createServer } from 'node:http'
import { verifyWebhookSignature } from '@luxdrive/sdk'

const secret = process.env.LUXDRIVE_WEBHOOK_SECRET
if (!secret) throw new Error('Set LUXDRIVE_WEBHOOK_SECRET')
const seen = new Set() // event ids already handled: a delivery can arrive more than once

createServer(async (req, res) => {
  if (req.method !== 'POST' || req.url !== '/luxdrive') {
    res.writeHead(404).end()
    return
  }

  // Verify the RAW bytes, before parsing JSON: re-serialised JSON would not match the signature.
  const chunks = []
  for await (const chunk of req) chunks.push(chunk)
  const raw = Buffer.concat(chunks)
  if (!verifyWebhookSignature(secret, req.headers['x-luxdrive-signature'], raw)) {
    res.writeHead(401).end()
    return
  }

  const event = JSON.parse(raw.toString('utf8'))
  // Answer quickly; do slow work after the response (or in a queue).
  res.writeHead(204).end()

  if (seen.has(event.id)) return
  seen.add(event.id)
  console.log(`${event.occurredAt} ${event.type} project=${event.projectId} target=${event.data?.targetType}:${event.data?.targetId}`)
}).listen(Number(process.env.PORT ?? 8787), () => console.log('listening on POST /luxdrive'))
