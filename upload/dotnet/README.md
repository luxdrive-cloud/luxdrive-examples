# Upload and download a file (.NET)

.NET 8 or later. Creates a document in a folder, uploads the file in parts, commits the version, downloads it again
and checks the SHA-256.

1. Put `LuxDrive.Sdk.1.1.0.nupkg` from your delivery page in a `packages` folder next to this README.
2. Create a personal access token under Settings > Developer with `files.read`, `files.write` and `versions.write`.
3. Find the ids with the [list-projects example](../../api/dotnet) (a project's root node id works as the folder), then:

```sh
export LUXDRIVE_URL=https://app.luxdrive.cloud
export LUXDRIVE_TOKEN=lxd_pat_...
dotnet run -- <projectId> <folderNodeId> ./A-101.dwg
```

The script shows `Idempotency-Key` on the create and the commit, `BaseVersionId` (a commit answers
`412 precondition_failed` when someone uploaded meanwhile) and the `202` answer of a commit that is still running:
it comes back without a `VersionId`, with `retryAfterSeconds` in `AdditionalData`.

See [SDKs](https://app.luxdrive.cloud/developers/sdks.html#upload-a-new-version).
