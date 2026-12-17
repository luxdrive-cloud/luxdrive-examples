"""Uploads a file as a new document, downloads it again and checks that the bytes match.

python upload.py <projectId> <folderNodeId> <file>
LUXDRIVE_URL    the origin that serves /api/v1, e.g. https://app.luxdrive.cloud
LUXDRIVE_TOKEN  a personal access token (lxd_pat_...) with files.read, files.write and versions.write
"""
import hashlib
import io
import json
import os
import sys
import time
import uuid

from luxdrive import create_client, errors
from luxdrive.api.documents import create_document, get_document_version_content
from luxdrive.api.me import get_me
from luxdrive.api.uploads import complete_upload_session, create_upload_session, upload_chunk
from luxdrive.models import (
    ApiProblem,
    CompleteUploadSessionRequest,
    CreateDocumentRequest,
    CreateUploadSessionRequest,
)
from luxdrive.types import File


def check(result):
    # sync() returns the success model or an ApiProblem for a documented error status.
    if isinstance(result, ApiProblem):
        raise RuntimeError(f"{result.status} {result.code}: {result.detail} (trace {result.trace_id})")
    return result


if len(sys.argv) != 4:
    sys.exit("usage: python upload.py <projectId> <folderNodeId> <file>   (list_projects.py prints the ids)")
project_id, folder_node_id, path = sys.argv[1:]
url, token = os.environ["LUXDRIVE_URL"], os.environ["LUXDRIVE_TOKEN"]


def with_idempotency_key():
    # with_headers() adds the header to every call of that client, so take a fresh client for each key.
    return create_client(url, token=token).with_headers({"Idempotency-Key": str(uuid.uuid4())})


client = create_client(url, token=token)
me = check(get_me.sync(client=client))  # tenant_id and user_id go into the request bodies below
with open(path, "rb") as f:
    data = f.read()
name = os.path.basename(path)

# 1. The document. Idempotency-Key: a retried request returns the first document instead of creating a second one.
document = check(create_document.sync(
    client=with_idempotency_key(),
    body=CreateDocumentRequest(
        tenant_id=me.tenant_id, project_id=project_id, node_id=folder_node_id, name=name, created_by=me.user_id),
))

# 2. An upload session. Read part_size and total_parts back: the server may raise the part size.
sha256 = hashlib.sha256(data).hexdigest()
session = check(create_upload_session.sync(
    document.document_id,
    client=client,
    body=CreateUploadSessionRequest(
        tenant_id=me.tenant_id, project_id=project_id, user_id=me.user_id, file_name=name, total_size=len(data),
        part_size=8 * 1024 * 1024, content_hash_sha_256=sha256, mime_type=None,
        base_version_id=document.current_version_id),
))
if session.protocol != "http-chunk":
    sys.exit(f'this server stores files in S3 ({session.protocol}); see "Uploading a version" in the developer guide')

# 3. The parts: 1-based, raw bytes. A PUT is idempotent, so a part that failed is simply sent again.
for part_no in range(1, session.total_parts + 1):
    chunk = data[(part_no - 1) * session.part_size: part_no * session.part_size]
    check(upload_chunk.sync(session.session_id, part_no, client=client, body=File(payload=io.BytesIO(chunk))))
    print(f"part {part_no}/{session.total_parts} sent")

# 4. The commit. A large file may still be committing when the request returns: the server then answers 202 with
#    retryAfterSeconds, and the SAME request, with the same Idempotency-Key, is repeated until it answers 200.
#    luxdrive-sdk 1.0.0 does not know the 202 answer and raises UnexpectedStatus for it, so both forms are handled.
def commit_once(committing):
    try:
        response = complete_upload_session.sync_detailed(
            session.session_id,
            document_id=document.document_id,
            client=committing,
            body=CompleteUploadSessionRequest(
                content_hash_sha_256=sha256, base_version_id=document.current_version_id),
        )
    except errors.UnexpectedStatus as unexpected:
        if unexpected.status_code != 202:
            raise
        return None, json.loads(unexpected.content)["retryAfterSeconds"]
    if response.status_code == 202:
        return None, json.loads(response.content)["retryAfterSeconds"]
    return check(response.parsed), 0


committing = with_idempotency_key()
while True:
    version, wait = commit_once(committing)
    if version is not None:
        break
    time.sleep(wait)
print(f"uploaded {name} as version {version.version_id} ({version.size_bytes} bytes)")

# 5. Download it again and compare. (Large files: stream with client.get_httpx_client().stream(...).)
content = check(get_document_version_content.sync(version.version_id, client=client))
downloaded = hashlib.sha256(content.payload.read()).hexdigest()
if downloaded != sha256:
    sys.exit(f"downloaded content differs: {downloaded} != {sha256}")
print("downloaded the version, SHA-256 matches")
