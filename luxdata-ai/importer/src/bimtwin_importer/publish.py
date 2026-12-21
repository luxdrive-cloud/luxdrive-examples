"""Publish a built twin into a LUXDrive project's `.twin/_fm/` folder.

The Digital twin page opens the bundle it finds there, so this is what links a twin to a
project. Files go through the public content API (`/api/v1`), never through a synced
folder, and the rules are the ones the CAD add-in publishes by:

- Folders are walked and created when missing. Losing a race to another publisher
  (409 node_name_conflict) means the folder is there now, so it is looked up again.
- A document is RESOLVED by name before it is created. One whose first upload never
  finished is hidden from listings but still owns its name.
- An existing document gets a NEW VERSION, based on the version that was read. If
  somebody else published in between the server answers 412 and nothing is overwritten.
- Creating a document and completing an upload carry idempotency keys.

Two things are added for a bundle of many files. A file whose content is already the
current version is not sent again, so a publish that broke off can be run again. And
`twin/viewer_model.json` goes last: it names the GLBs, so a reader who opens the page
during a first publish finds no twin yet, not one with storeys missing.

The token is read from LUXDRIVE_TOKEN and is never an argument: a command line ends up in
shell history and process lists.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

DEFAULT_SERVER = "https://app.luxdrive.cloud"
TARGET_FOLDER = ".twin/_fm"
#: LUXData packages (`luxdata package`), one sub-folder each, listed by Web Admin > CAFM > Robot datasets.
PACKAGES_FOLDER = ".twin/_luxdata"
PACKAGE_MANIFEST = "package.json"
PACKAGE_FORMAT = "luxdata-package"
BUNDLE = "twin/viewer_model.json"
ROOMS = "twin/rooms_model.json"
PART_SIZE = 8 * 1024 * 1024
TIMEOUT_S = 120
MIME_TYPES = {".glb": "model/gltf-binary", ".json": "application/json", ".jsonl": "application/x-ndjson"}

#: (method, url, headers, body) -> (status, headers with lower-case names, body)
Transport = Callable[[str, str, dict, "bytes | None"], "tuple[int, dict, bytes]"]


class PublishError(Exception):
    """Something the person running the command has to act on."""


class ApiError(PublishError):
    def __init__(self, status: int, code: str | None, detail: str | None, operation: str):
        self.status = status
        self.code = code
        super().__init__(f"{operation}: {status} {code or ''} {detail or ''}".rstrip())


class NetworkError(PublishError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    # urllib would carry the Authorization header along to wherever the redirect points.
    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def http_transport(method: str, url: str, headers: dict, body: bytes | None) -> tuple[int, dict, bytes]:
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with _opener.open(request, timeout=TIMEOUT_S) as response:
            return response.status, {k.lower(): v for k, v in response.headers.items()}, response.read()
    except urllib.error.HTTPError as error:
        with error:
            return error.code, {k.lower(): v for k, v in error.headers.items()}, error.read(65536)
    except (urllib.error.URLError, OSError) as error:
        host = urllib.parse.urlsplit(url).netloc
        raise NetworkError(f"{method} {host}: {getattr(error, 'reason', error)}") from error


# ---- what is published -----------------------------------------------------------------


@dataclass(frozen=True)
class PlannedFile:
    path: str  # inside the bundle folder, e.g. geometry/arc1f.glb
    local: Path
    size: int


def plan(data_dir: Path) -> list[PlannedFile]:
    """The files the viewer will ask for, the bundle itself last.

    Read from the bundle and not from the folder: geometry/ also holds id lists and
    stamps the viewer never loads.
    """
    bundle_file = data_dir / BUNDLE
    if not bundle_file.is_file():
        raise PublishError(f"no {BUNDLE} under {data_dir} - run the 'viewer' command first")
    bundle = json.loads(bundle_file.read_text(encoding="utf-8"))

    urls = [entry.get("url") for entry in bundle.get("geometrySets") or []]
    urls.append(bundle.get("geometryFile"))
    paths = sorted({_inside(url) for url in urls if url})
    if not paths:
        raise PublishError(f"{BUNDLE} names no geometry, so the viewer would show an empty scene")
    if (data_dir / ROOMS).is_file():
        paths.append(ROOMS)
    paths.append(BUNDLE)

    missing = [path for path in paths if not (data_dir / path).is_file()]
    if missing:
        raise PublishError("the bundle names files that are not there: " + ", ".join(missing))
    planned = [PlannedFile(path, data_dir / path, (data_dir / path).stat().st_size) for path in paths]
    empty = [file.path for file in planned if file.size == 0]
    if empty:
        raise PublishError("empty files are not published: " + ", ".join(empty))
    return planned


def _inside(url: str) -> str:
    """`/data/geometry/x.glb`, as the viewer bundle has it, as a path in the data folder."""
    path = url.removeprefix("/data/").lstrip("/")
    parts = path.split("/")
    # The viewer lists the bundle folder and its direct sub-folders, nothing deeper.
    if len(parts) != 2 or any(part in ("", ".", "..") for part in parts) or "\\" in path or ":" in path:
        raise PublishError(f"the bundle names a file outside its folder: {url}")
    return path



def plan_package(folder: Path) -> tuple[str, list[PlannedFile]]:
    """A package `luxdata package` wrote: its id and its files, package.json last.

    Every file the manifest lists must be there with the size and SHA-256 it lists, and nothing else is sent: a
    reader who downloads the package gets exactly what package.json promises. The manifest goes last, so a page
    that lists packages during a first publish does not show one with files missing.
    """
    manifest_file = folder / PACKAGE_MANIFEST
    if not manifest_file.is_file():
        raise PublishError(f"no {PACKAGE_MANIFEST} under {folder} - run 'luxdata package' first")
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    if manifest.get("format") != PACKAGE_FORMAT:
        raise PublishError(f"{PACKAGE_MANIFEST} is not a {PACKAGE_FORMAT} manifest")
    package_id = manifest.get("package_id") or ""
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", package_id):
        raise PublishError(f"'{package_id}' is not a package id")
    planned, problems = [], []
    for entry in manifest.get("files") or []:
        path = entry.get("path") or ""
        parts = path.split("/")
        if any(part in ("", ".", "..") for part in parts) or "\\" in path or ":" in path or path == PACKAGE_MANIFEST:
            raise PublishError(f"the manifest names a file outside the package: {path}")
        local = folder / path
        if not local.is_file():
            problems.append(f"{path} is missing")
        elif local.stat().st_size != entry.get("size") or _sha256(local) != entry.get("sha256"):
            problems.append(f"{path} is not the file the manifest lists")
        else:
            planned.append(PlannedFile(path, local, entry["size"]))
    if problems:
        raise PublishError("; ".join(problems))
    if not planned:
        raise PublishError(f"{PACKAGE_MANIFEST} lists no files")
    planned.append(PlannedFile(PACKAGE_MANIFEST, manifest_file, manifest_file.stat().st_size))
    return package_id, planned

# ---- the content API -------------------------------------------------------------------


class Client:
    def __init__(self, server: str, token: str, transport: Transport = http_transport,
                 sleep: Callable[[float], None] = time.sleep):
        parts = urllib.parse.urlsplit(server)
        if parts.scheme != "https" or not parts.hostname or parts.username or parts.query or parts.path not in ("", "/"):
            raise PublishError("the server must be an https origin, e.g. " + DEFAULT_SERVER)
        if not token or any(c.isspace() for c in token):
            raise PublishError("set LUXDRIVE_TOKEN to a token with the scopes "
                               "projects.read, files.read, files.write and versions.write")
        self._base = f"https://{parts.netloc}"
        self._token = token
        self._transport = transport
        self._sleep = sleep

    def call(self, operation: str, method: str, path: str, body: dict | None = None,
             query: dict | None = None, idempotency_key: str | None = None):
        payload = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json"} if payload is not None else {}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        return self._send(operation, method, path, headers, payload, query)

    def put_chunk(self, session_id: str, part_no: int, data: bytes) -> None:
        """One part. Sent again after a passing failure: a part is addressed by its number."""
        path = f"/api/v1/upload-sessions/{_quote(session_id)}/chunks/{part_no}"
        headers = {"Content-Type": "application/octet-stream"}
        self._retry(lambda: self._send("UploadChunk", "PUT", path, headers, data))

    def put_presigned(self, url: str, data: bytes, sha256: bytes) -> str:
        """A part sent straight to the object store. The URL is the permission: no token."""
        if urllib.parse.urlsplit(url).scheme != "https":
            raise PublishError("the server handed out an upload address that is not https")
        headers = {
            "Content-Type": "application/octet-stream",
            "x-amz-checksum-sha256": base64.b64encode(sha256).decode("ascii"),
        }

        def send() -> str:
            status, reply, _ = self._transport("PUT", url, headers, data)
            if not 200 <= status < 300:
                raise ApiError(status, "storage_upload_failed", None, "UploadPart")
            return reply.get("etag", "")

        return self._retry(send)

    def _retry(self, send):
        for wait in (1, 4, None):
            try:
                return send()
            except (ApiError, NetworkError) as error:
                passing = isinstance(error, NetworkError) or error.status in (429, 502, 503, 504)
                if not passing or wait is None:
                    raise
                self._sleep(wait)

    def _send(self, operation, method, path, headers, payload, query=None):
        url = self._base + path + ("?" + urllib.parse.urlencode(query) if query else "")
        # A named agent: some proxies refuse the one urllib sends by default.
        headers = {**headers, "Authorization": f"Bearer {self._token}", "Accept": "application/json",
                   "User-Agent": "bimtwin-importer"}
        status, _, raw = self._transport(method, url, headers, payload)
        if 200 <= status < 300:
            return json.loads(raw) if raw else None
        code = detail = None
        try:
            problem = json.loads(raw)
            if isinstance(problem, dict):
                code, detail = problem.get("code"), problem.get("detail")
        except ValueError:  # a proxy's HTML page
            pass
        raise ApiError(status, code, detail, operation)


def _quote(value: str) -> str:
    return urllib.parse.quote(str(value), safe="")


# ---- publishing ------------------------------------------------------------------------


def find_project(client: Client, wanted: str) -> dict:
    projects = client.call("ListAccessibleProjects", "GET", "/api/v1/projects") or []
    found = [p for p in projects if p.get("projectId") == wanted] or [p for p in projects if p.get("name") == wanted]
    if not found:
        raise PublishError(f"no accessible project has the id or the exact name '{wanted}'")
    if len(found) > 1:
        raise PublishError(f"{len(found)} projects are named '{wanted}': pass the project id")
    project = found[0]
    if project.get("readOnly"):
        raise PublishError(f"project '{project.get('name')}' is read-only, so nothing is published to it")
    if not project.get("tenantId"):
        raise PublishError("the project listing has no tenantId, which creating folders and documents needs")
    return project


def document_key(project_id: str, folder_id: str, name: str) -> str:
    """Stable for one (project, folder, name), so a retry cannot make a second document.

    The name is hashed: a header must be ASCII and the server keeps at most 128 characters.
    """
    digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]
    return f"bimtwin-doc-{project_id}-{folder_id}-{digest}"


@dataclass
class Result:
    uploaded: list[str]
    unchanged: list[str]


def publish(client: Client, project: dict, files: list[PlannedFile],
            log: Callable[[str], None] = lambda text: None, target: str = TARGET_FOLDER) -> Result:
    """Each file into `target` (a path from the project root) at its own path, creating folders on the way."""
    result = Result([], [])
    try:
        user_id = client.call("GetMe", "GET", "/api/v1/me")["userId"]
        root = client.call("GetProjectRoot", "GET", f"/api/v1/projects/{_quote(project['projectId'])}/root")["rootNodeId"]
        bundle_folder = _ensure_path(client, project, root, target)
        folders: dict[str, str] = {"": bundle_folder}
        for file in files:
            folder, _, name = file.path.rpartition("/")
            if folder not in folders:
                folders[folder] = _ensure_path(client, project, bundle_folder, folder)
            sent = _publish_file(client, project, folders[folder], file, name, user_id)
            (result.uploaded if sent else result.unchanged).append(file.path)
            log(f"  {'uploaded ' if sent else 'unchanged'}  {file.path}  ({file.size / 1024:,.0f} KB)")
    except ApiError as error:
        if error.code == "project_archived":
            raise PublishError("the project is archived (ISO Mode) and refuses every write") from error
        raise
    return result


def _ensure_path(client: Client, project: dict, parent: str, path: str) -> str:
    for name in path.split("/"):
        found = _child_folder(client, parent, name)
        if found is None:
            try:
                found = client.call("CreateNode", "POST", "/api/v1/nodes", {
                    "tenantId": project["tenantId"], "projectId": project["projectId"],
                    "parentNodeId": parent, "nodeType": "PHYSICAL_FOLDER", "name": name,
                })["id"]
            except ApiError as error:
                if error.status != 409 or error.code != "node_name_conflict":
                    raise
                found = _child_folder(client, parent, name)
                if found is None:
                    raise PublishError(f"'{name}' exists but is not a folder") from error
        parent = found
    return parent


def _child_folder(client: Client, parent: str, name: str) -> str | None:
    for child in client.call("GetNodeChildren", "GET", f"/api/v1/nodes/{_quote(parent)}/children") or []:
        if child.get("type") != "DOCUMENT" and child.get("name", "").lower() == name.lower():
            return child["id"]
    return None


def _publish_file(client: Client, project: dict, folder_id: str, file: PlannedFile, name: str, user_id: str) -> bool:
    digest = _sha256(file.local)
    document_id, base = None, None
    try:
        found = client.call("ResolveDocument", "GET", f"/api/v1/nodes/{_quote(folder_id)}/documents/resolve",
                            query={"name": name})
        document_id, base = found["documentId"], found.get("currentVersionId")
    except ApiError as error:
        if error.status != 404:
            raise
    if document_id is None:
        document_id = client.call("CreateDocument", "POST", "/api/v1/documents", {
            "tenantId": project["tenantId"], "projectId": project["projectId"], "nodeId": folder_id,
            "name": name, "createdBy": user_id,
        }, idempotency_key=document_key(project["projectId"], folder_id, name))["documentId"]
    elif base:
        current = client.call("GetDocumentMetadata", "GET", f"/api/v1/documents/{_quote(document_id)}/metadata")
        # The same version must carry the hash: a newer one is left to the 412 below.
        if current.get("versionId") == base and (current.get("contentHashSha256") or "").lower() == digest:
            return False
    _upload(client, project, document_id, base, file, name, digest, user_id)
    return True


def _upload(client: Client, project: dict, document_id: str, base: str | None, file: PlannedFile,
            name: str, digest: str, user_id: str) -> None:
    # baseVersionId null means "this document still has no version", not "do not check".
    session = client.call("CreateUploadSession", "POST", f"/api/v1/documents/{_quote(document_id)}/upload-sessions", {
        "projectId": project["projectId"], "userId": user_id, "fileName": name, "totalSize": file.size,
        "partSize": PART_SIZE, "contentHashSha256": digest,
        "mimeType": MIME_TYPES.get(Path(name).suffix.lower(), "application/octet-stream"),
        "baseVersionId": base, "clientOperationId": f"bimtwin-publish-{uuid.uuid4().hex}",
    })
    session_id = session["sessionId"]
    session_path = f"/api/v1/upload-sessions/{_quote(session_id)}"
    part_size = session.get("partSize") or PART_SIZE
    total = session.get("totalParts") or -(-file.size // part_size)
    protocol = str(session.get("protocol")).lower()
    try:
        with file.local.open("rb") as handle:
            for part_no in range(1, total + 1):
                data = handle.read(part_size)
                if protocol == "http-chunk":
                    client.put_chunk(session_id, part_no, data)
                elif protocol == "s3-multipart":
                    part = hashlib.sha256(data)
                    size = {"sizeBytes": len(data), "checksumSha256": part.hexdigest()}
                    urls = client.call("CreateUploadPartUrls", "POST", f"{session_path}/parts/presign",
                                       {"parts": [{"partNo": part_no, **size}]})
                    etag = client.put_presigned(urls["parts"][0]["url"], data, part.digest())
                    client.call("ReportUploadPart", "POST", f"{session_path}/parts/{part_no}", {**size, "eTag": etag})
                else:
                    raise PublishError(f"unsupported upload protocol: {protocol}")
        client.call("CompleteUploadSession", "POST", f"{session_path}/complete",
                    {"contentHashSha256": digest, "baseVersionId": base},
                    query={"documentId": document_id}, idempotency_key=f"bimtwin-complete-{session_id}")
    except BaseException as error:  # Ctrl+C too: an open session would linger on the server
        try:
            client.call("AbortUploadSession", "POST", f"{session_path}/abort")
        except PublishError:
            pass
        if isinstance(error, ApiError) and error.status == 412:
            raise PublishError(f"{file.path}: someone else published a newer version; nothing was overwritten. "
                               "Run the command again to publish on top of it.") from error
        raise


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()
