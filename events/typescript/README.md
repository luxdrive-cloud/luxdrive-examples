# Follow the event feed (TypeScript)

Node 18 or later. Reads `GET /api/v1/events` from a cursor, prints each change and stores the cursor in
`cursor.txt`, so a restart continues where it stopped. Use the feed when you cannot receive webhooks (no public
HTTPS address) or to catch up after your webhook receiver was down.

1. Put `luxdrive-sdk-1.1.0.tgz` from your delivery page in this folder, then `npm install`.
2. Create a personal access token under Settings > Developer with `changes.read`.
3. Run it:

```sh
export LUXDRIVE_URL=https://app.luxdrive.cloud
export LUXDRIVE_TOKEN=lxd_pat_...
export LUXDRIVE_PROJECT_ID=...        # optional: one project only
npm start                             # POLL_SECONDS=0 npm start reads once and stops
```

Delivery is at-least-once: de-duplicate on the event `id`, order on `sequence`. Delete `cursor.txt` to read the
feed from the beginning. Event types and fields are in [Webhooks & events](https://app.luxdrive.cloud/developers/webhooks.html).
