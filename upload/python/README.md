# Upload and download a file (Python)

Python 3.11 or later. Creates a document in a folder, uploads the file in parts, commits the version, downloads it
again and checks the SHA-256.

```sh
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install ./luxdrive_sdk-1.1.0-py3-none-any.whl   # the wheel from your delivery page

export LUXDRIVE_URL=https://app.luxdrive.cloud
export LUXDRIVE_TOKEN=lxd_pat_...                   # files.read, files.write, versions.write
python upload.py <projectId> <folderNodeId> ./A-101.dwg
```

Find the ids with the [list-projects example](../../api/python); a project's root node id works as the folder.
The script shows `Idempotency-Key` on the create and the commit, `base_version_id` (a commit answers
`412 precondition_failed` when someone uploaded meanwhile) and the `202` answer of a commit that is still running.
`luxdrive-sdk` 1.1.0 models that `202`; 1.0.0 raised `UnexpectedStatus` for it. The script handles both, so it runs
with either.

See [SDKs](https://app.luxdrive.cloud/developers/sdks.html#upload-a-new-version).
