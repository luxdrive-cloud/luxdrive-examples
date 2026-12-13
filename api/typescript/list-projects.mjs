// Lists the projects your token can see and the top level of each one.
//   LUXDRIVE_URL    the origin that serves /api/v1, e.g. https://app.luxdrive.cloud
//   LUXDRIVE_TOKEN  a personal access token (lxd_pat_...) with projects.read and content.read
import { createLuxDriveClient } from '@luxdrive/sdk'

const client = createLuxDriveClient({
  baseUrl: process.env.LUXDRIVE_URL,
  token: process.env.LUXDRIVE_TOKEN,
})

// Calls never throw for an HTTP error: each returns { data, error, response }.
function check({ data, error, response }) {
  if (error) throw new Error(`${response.status} ${error.code}: ${error.detail} (trace ${error.traceId})`)
  return data
}

const projects = check(await client.api.GET('/api/v1/projects'))
for (const project of projects) {
  console.log(`\n${project.name}`)
  const root = check(await client.api.GET('/api/v1/projects/{projectId}/root', { params: { path: { projectId: project.projectId } } }))
  const children = check(await client.api.GET('/api/v1/nodes/{nodeId}/children', { params: { path: { nodeId: root.rootNodeId } } }))
  for (const child of children) {
    console.log(`  ${child.documentId ? 'file  ' : 'folder'} ${child.name}`)
  }
}
