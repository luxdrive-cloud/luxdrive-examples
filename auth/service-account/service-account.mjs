// An unattended integration: signs in as a service account (OAuth Client Credentials) and lists its projects.
//   LUXDRIVE_URL            the origin that serves /api/v1, e.g. https://app.luxdrive.cloud
//   LUXDRIVE_CLIENT_ID      the service account's client id
//   LUXDRIVE_CLIENT_SECRET  its secret (lxd_sk_..., shown once when it was created)
import { createLuxDriveClient } from '@luxdrive/sdk'

const baseUrl = process.env.LUXDRIVE_URL
const clientId = process.env.LUXDRIVE_CLIENT_ID
const clientSecret = process.env.LUXDRIVE_CLIENT_SECRET
if (!baseUrl || !clientId || !clientSecret) throw new Error('Set LUXDRIVE_URL, LUXDRIVE_CLIENT_ID and LUXDRIVE_CLIENT_SECRET')

// A service account token lasts 15 minutes. Keep it, and fetch a new one a minute before it runs out.
let cached = { token: '', expiresAt: 0 }
async function serviceToken() {
  if (Date.now() < cached.expiresAt - 60_000) return cached.token
  const response = await fetch(new URL('/api/oauth/token', baseUrl), {
    method: 'POST',
    body: new URLSearchParams({ grant_type: 'client_credentials', client_id: clientId, client_secret: clientSecret }),
  })
  const body = await response.json()
  if (!response.ok) throw new Error(`token: ${response.status} ${body.error ?? ''} ${body.error_description ?? ''}`)
  cached = { token: body.access_token, expiresAt: Date.now() + body.expires_in * 1000 }
  console.log(`signed in as the service account (scopes: ${body.scope})`)
  return cached.token
}

// The SDK calls the function before every request, so a long-running job never sends an expired token.
const client = createLuxDriveClient({ baseUrl, token: serviceToken })

const { data: projects, error, response } = await client.api.GET('/api/v1/projects')
if (error) throw new Error(`${response.status} ${error.code}: ${error.detail} (trace ${error.traceId})`)
if (projects.length === 0) console.log('No projects yet: grant the service account access to a project first.')
for (const project of projects) console.log(`${project.projectId}  ${project.name}`)
