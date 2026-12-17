// Follows the event feed: prints every change, remembers where it stopped, and picks up there on the next start.
//   LUXDRIVE_URL         the origin that serves /api/v1, e.g. https://app.luxdrive.cloud
//   LUXDRIVE_TOKEN       a personal access token (lxd_pat_...) with changes.read
//   LUXDRIVE_PROJECT_ID  optional: follow one project only
//   POLL_SECONDS         how long to wait once the feed is caught up (default 30); 0 = read once and stop
import { readFile, rename, writeFile } from 'node:fs/promises'
import { createLuxDriveClient } from '@luxdrive/sdk'

const client = createLuxDriveClient({ baseUrl: process.env.LUXDRIVE_URL, token: process.env.LUXDRIVE_TOKEN })
const projectId = process.env.LUXDRIVE_PROJECT_ID || undefined
const pollSeconds = Number(process.env.POLL_SECONDS ?? 30)
const cursorFile = 'cursor.txt'

// The cursor is the sequence of the last event handled, kept as a string. Without one the feed starts at '0'.
let cursor = (await readFile(cursorFile, 'utf8').catch(() => '0')).trim()
const seen = new Set() // delivery is at-least-once: an event can come twice, so de-duplicate on its id

async function saveCursor(value) {
  await writeFile(cursorFile + '.tmp', value) // write and rename, so a crash never leaves half a cursor
  await rename(cursorFile + '.tmp', cursorFile)
}

for (;;) {
  // events() pages through GET /api/v1/events until the feed is caught up, then the loop ends.
  for await (const event of client.events({ cursor, projectId })) {
    if (!seen.has(event.id)) {
      seen.add(event.id)
      console.log(`${event.sequence} ${event.occurredAt} ${event.type} project=${event.projectId}`)
    }
    cursor = String(event.sequence)
    await saveCursor(cursor) // after handling the event: a restart never skips one, at worst repeats one
  }
  if (pollSeconds <= 0) break
  await new Promise((resolve) => setTimeout(resolve, pollSeconds * 1000))
}
