# Webhook receiver (Node)

Node 18 or later. Receives deliveries, checks the `X-LuxDrive-Signature` header with the SDK and prints each event.

1. Put `luxdrive-sdk-1.0.0.tgz` from your delivery page in this folder, then `npm install`.
2. Make the receiver reachable over HTTPS (a reverse proxy or a tunnel) and create a webhook subscription that
   points at `https://<your host>/luxdrive`. Keep the secret it shows you.
3. Run it:

```sh
export LUXDRIVE_WEBHOOK_SECRET=...
npm start
```

A delivery can arrive more than once; use the event `id` to handle each one once. Event types, retries and the
signature format are in [Webhooks](https://app.luxdrive.cloud/developers/webhooks.html).
