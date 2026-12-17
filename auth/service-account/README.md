# Service account (TypeScript)

Node 18 or later. For integrations that run without a person: a nightly job, a building gateway, a sync with another
system. The service account signs in with OAuth **Client Credentials** and lists the projects it can see.

1. An organization administrator creates the service account in LUXDrive under **Settings > Developer > Apps &
   service accounts** (type **Service**), with the scopes it needs (here `projects.read`), and copies its client id
   and secret (`lxd_sk_...`, shown once).
2. A service account sees **nothing** until it is given access to projects, the same way as a person: add it to a
   project with the role it needs.
3. Put `luxdrive-sdk-1.0.0.tgz` from your delivery page in this folder, then `npm install`, then:

```sh
export LUXDRIVE_URL=https://app.luxdrive.cloud
export LUXDRIVE_CLIENT_ID=...
export LUXDRIVE_CLIENT_SECRET=lxd_sk_...
npm start
```

Its tokens last 15 minutes; the script fetches a new one before the old one runs out. Disabling the service account
refuses its live tokens at once. Keep the secret in your secret store, never in code. See
[Authentication](https://app.luxdrive.cloud/developers/authentication.html#service-accounts-client-credentials).
