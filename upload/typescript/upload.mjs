// Uploads a file as a new document, downloads it again and checks that the bytes match.
//   node upload.mjs <projectId> <folderNodeId> <file>
//   LUXDRIVE_URL    the origin that serves /api/v1, e.g. https://app.luxdrive.cloud
//   LUXDRIVE_TOKEN  a personal access token (lxd_pat_...) with files.read, files.write and versions.write
import { createHash, randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { basename } from 'node:path'
import { createLuxDriveClient } from '@luxdrive/sdk'

const [projectId, folderNodeId, filePath] = process.argv.slice(2)
if (!projectId || !folderNodeId || !filePath) {
  console.error('usage: node upload.mjs <projectId> <folderNodeId> <file>   (list-projects prints the ids)')
  process.exit(2)
}

const client = createLuxDriveClient({ baseUrl: process.env.LUXDRIVE_URL, token: process.env.LUXDRIVE_TOKEN })

// Calls never throw for an HTTP error: each returns { data, error, response }.
function check({ data, error, response }) {
  if (error) throw new Error(`${response.status} ${error.code}: ${error.detail} (trace ${error.traceId})`)
  return data
}

const me = check(await client.api.GET('/api/v1/me')) // tenantId and userId go into the request bodies below
const bytes = await readFile(filePath)
const name = basename(filePath)

// 1. The document. Idempotency-Key: if this request is retried, the server returns the first document instead of
//    creating a second one.
const document = check(await client.api.POST('/api/v1/documents', {
  body: { tenantId: me.tenantId, projectId, nodeId: folderNodeId, name, createdBy: me.userId, readOnly: false, sourceDocumentId: null },
  headers: { 'Idempotency-Key': randomUUID() },
}))

// 2. An upload session. Read partSize and totalParts back: the server may raise the part size. baseVersionId is the
//    version you started from (none for a new document); the commit fails with 412 if someone uploaded in between.
const sha256 = createHash('sha256').update(bytes).digest('hex')
const session = check(await client.api.POST('/api/v1/documents/{documentId}/upload-sessions', {
  params: { path: { documentId: document.documentId } },
  body: {
    tenantId: me.tenantId, projectId, userId: me.userId, fileName: name, totalSize: bytes.byteLength,
    partSize: 8 * 1024 * 1024, contentHashSha256: sha256, mimeType: null, baseVersionId: document.currentVersionId,
    clientOperationId: null,
  },
}))
if (session.protocol !== 'http-chunk') {
  throw new Error(`this server stores files in S3 (${session.protocol}); see "Uploading a version" in the developer guide`)
}

// 3. The parts: 1-based, raw bytes. A PUT is idempotent, so a part that failed is simply sent again.
for (let partNo = 1; partNo <= session.totalParts; partNo++) {
  const chunk = bytes.subarray((partNo - 1) * session.partSize, partNo * session.partSize)
  check(await client.api.PUT('/api/v1/upload-sessions/{sessionId}/chunks/{partNo}', {
    params: { path: { sessionId: session.sessionId, partNo } },
    body: chunk,
    bodySerializer: () => chunk,
  }))
  console.log(`part ${partNo}/${session.totalParts} sent`)
}

// 4. The commit. A large file may still be committing when the request returns: the server then answers 202 with
//    retryAfterSeconds, and the SAME request, with the same Idempotency-Key, is repeated until it answers 200.
const commitKey = randomUUID()
let version
for (;;) {
  const result = await client.api.POST('/api/v1/upload-sessions/{sessionId}/complete', {
    params: { path: { sessionId: session.sessionId }, query: { documentId: document.documentId } },
    body: { contentHashSha256: sha256, baseVersionId: document.currentVersionId },
    headers: { 'Idempotency-Key': commitKey },
  })
  const data = check(result)
  if (result.response.status !== 202) { version = data; break }
  await new Promise((resolve) => setTimeout(resolve, data.retryAfterSeconds * 1000))
}
console.log(`uploaded ${name} as version ${version.versionId} (${version.sizeBytes} bytes)`)

// 5. Download it again (parseAs 'stream' for large files) and compare.
const content = check(await client.api.GET('/api/v1/document-versions/{versionId}/content', {
  params: { path: { versionId: version.versionId } },
  parseAs: 'arrayBuffer',
}))
const downloaded = createHash('sha256').update(Buffer.from(content)).digest('hex')
if (downloaded !== sha256) throw new Error(`downloaded content differs: ${downloaded} != ${sha256}`)
console.log(`downloaded ${content.byteLength} bytes, SHA-256 matches`)
