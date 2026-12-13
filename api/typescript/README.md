# List projects (TypeScript)

Node 18 or later.

1. Put `luxdrive-sdk-1.0.0.tgz` from your delivery page in this folder, then `npm install`.
2. Create a personal access token in LUXDrive under Settings > Developer, with `projects.read` and `content.read`.
3. Run it:

```sh
export LUXDRIVE_URL=https://app.luxdrive.cloud
export LUXDRIVE_TOKEN=lxd_pat_...
npm start
```

See [SDKs](https://app.luxdrive.cloud/developers/sdks.html) for uploads, downloads, conversions and the event feed.
