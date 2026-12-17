# luxctl in CI

`luxctl` is the LUXDrive command line, for shells and CI: list, make folders, upload, download and delete with a
personal access token. It comes for Windows and Linux on your delivery page; put it on the `PATH` of the build
machine.

`publish-build.sh` uploads a build output to a LUXDrive folder and downloads it again (checksum-verified):

```sh
export LUXCTL_ENDPOINT=https://app.luxdrive.cloud
export LUXCTL_TOKEN=lxd_pat_...       # from your CI secret store: files.read, files.write, versions.write
export PROJECT_ID=... FOLDER_NODE_ID=...
./publish-build.sh dist/model.ifc
```

Find the ids with `luxctl content ls` (your projects) and `luxctl content ls <nodeId>` (a folder).

On a workstation, sign in once instead of setting `LUXCTL_TOKEN`; reading the token from stdin keeps it out of the
shell history:

```sh
echo "$LUXDRIVE_TOKEN" | luxctl auth login --token-stdin --endpoint https://app.luxdrive.cloud
luxctl content ls
luxctl content upload ./model.ifc --project <projectId> --parent <nodeId>   # chunked, resumable
luxctl content download <documentId> -o ./model.ifc                       # --version <versionId> for an older one
luxctl content rm <documentId> --yes                                       # to the recycle bin
```

See [Command line](https://app.luxdrive.cloud/developers/sdks.html#command-line-luxctl).
