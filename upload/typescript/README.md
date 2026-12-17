# Upload and download a file (TypeScript)

Node 18 or later. Creates a document in a folder, uploads the file in parts, commits the version, downloads it again
and checks the SHA-256.

1. Put `luxdrive-sdk-1.1.0.tgz` from your delivery page in this folder, then `npm install`.
2. Create a personal access token under Settings > Developer with `files.read`, `files.write` and `versions.write`.
3. Find a project id and a folder node id with the [list-projects example](../../api/typescript) (the root node id
   of a project works), then run:

```sh
export LUXDRIVE_URL=https://app.luxdrive.cloud
export LUXDRIVE_TOKEN=lxd_pat_...
node upload.mjs <projectId> <folderNodeId> ./A-101.dwg
```

What the script shows:

- `Idempotency-Key` on the create and the commit, so a retried request never makes a second document or version.
- `baseVersionId`: the commit answers `412 precondition_failed` if someone uploaded a newer version meanwhile.
- The `202` answer of a commit that is still running, repeated with the same key until it answers `200`.

A server that stores files in S3 answers `protocol: s3-multipart`; parts then go to presigned URLs. See
[Uploading a version](https://app.luxdrive.cloud/developers/conventions.html#uploading-a-version) and
[SDKs](https://app.luxdrive.cloud/developers/sdks.html#upload-a-new-version).
