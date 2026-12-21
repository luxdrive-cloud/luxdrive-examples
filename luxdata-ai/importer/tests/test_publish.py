"""Publishing into `.twin/_fm`, against an in-memory stand-in for the content API."""

import hashlib
import json
import urllib.parse

import pytest

from bimtwin_importer import publish as pub

PROJECT = {"projectId": "p1", "name": "Test", "tenantId": "t1", "readOnly": False}


class Server:
    """Just enough of /api/v1 to hold folders, documents and versions."""

    def __init__(self, protocol="http-chunk", project=PROJECT):
        self.protocol, self.projects = protocol, [project]
        self.nodes = {"root": {"id": "root", "name": "", "type": "ROOT", "parent": None}}
        self.documents, self.sessions = {}, {}
        self.fail = {}  # end of "METHOD path" -> replies to give first
        self.aborted = []

    def __call__(self, method, url, headers, body):
        parts = urllib.parse.urlsplit(url)
        path, query = parts.path, dict(urllib.parse.parse_qsl(parts.query))
        for suffix, replies in self.fail.items():
            if f"{method} {path}".endswith(suffix) and replies:
                reply = replies.pop(0)
                if isinstance(reply, Exception):
                    raise reply
                return reply[0], {}, json.dumps({"code": reply[1]}).encode()
        if parts.netloc == "store.example":
            assert "Authorization" not in headers, "the token must not go to the object store"
            _, session, part_no = path.split("/")
            self.sessions[session]["parts"][int(part_no)] = body
            return 200, {"etag": '"e"'}, b""
        assert headers["Authorization"] == "Bearer tok"
        key = headers.get("Idempotency-Key", "")
        assert key.isascii() and len(key) <= 128
        is_json = headers.get("Content-Type") == "application/json"
        status, data = self.route(method, path.removeprefix("/api/v1/").split("/"), query,
                                  json.loads(body) if is_json else body)
        return status, {}, b"" if data is None else json.dumps(data).encode()

    def route(self, method, path, query, body):
        match (method, *path):
            case ("GET", "me"):
                return 200, {"userId": "u1"}
            case ("GET", "projects"):
                return 200, self.projects
            case ("GET", "projects", _, "root"):
                return 200, {"rootNodeId": "root"}
            case ("GET", "nodes", node, "children"):
                return 200, [n for n in self.nodes.values() if n["parent"] == node]
            case ("POST", "nodes"):
                node = {"id": f"n{len(self.nodes)}", "name": body["name"], "type": body["nodeType"],
                        "parent": body["parentNodeId"]}
                self.nodes[node["id"]] = node
                return 201, node
            case ("GET", "nodes", node, "documents", "resolve"):
                for d in self.documents.values():
                    if d["nodeId"] == node and d["name"] == query["name"]:
                        return 200, {"documentId": d["id"], "name": d["name"], "currentVersionId": d["version"]}
                return 404, {"code": "not_found"}
            case ("POST", "documents"):
                d = {"id": f"d{len(self.documents)}", "nodeId": body["nodeId"], "name": body["name"],
                     "version": None, "hash": None, "content": None, "versions": 0}
                self.documents[d["id"]] = d
                return 201, {"documentId": d["id"]}
            case ("GET", "documents", doc, "metadata"):
                d = self.documents[doc]
                return 200, {"versionId": d["version"], "contentHashSha256": d["hash"]}
            case ("POST", "documents", doc, "upload-sessions"):
                sid = f"s{len(self.sessions)}"
                self.sessions[sid] = {"parts": {}, "base": body["baseVersionId"]}
                return 201, {"sessionId": sid, "protocol": self.protocol, "partSize": 4,
                             "totalParts": -(-body["totalSize"] // 4)}
            case ("PUT", "upload-sessions", sid, "chunks", no):
                self.sessions[sid]["parts"][int(no)] = body
                return 200, None
            case ("POST", "upload-sessions", sid, "parts", "presign"):
                return 200, {"parts": [{"url": f"https://store.example/{sid}/{body['parts'][0]['partNo']}"}]}
            case ("POST", "upload-sessions", sid, "parts", _):
                return 200, None
            case ("POST", "upload-sessions", sid, "abort"):
                self.aborted.append(sid)
                return 200, None
            case ("POST", "upload-sessions", sid, "complete"):
                session, d = self.sessions[sid], self.documents[query["documentId"]]
                if session["base"] != d["version"]:
                    return 412, {"code": "version_conflict"}
                content = b"".join(session["parts"][i] for i in sorted(session["parts"]))
                assert hashlib.sha256(content).hexdigest() == body["contentHashSha256"]
                d["versions"] += 1
                d.update(version=f"{d['id']}v{d['versions']}", hash=body["contentHashSha256"], content=content)
                return 200, {"versionId": d["version"], "eTag": "e"}
        raise AssertionError((method, path))

    def tree(self):
        def where(node):
            n = self.nodes[node]
            return "" if n["parent"] is None else f"{where(n['parent'])}{n['name']}/"
        return {where(d["nodeId"]) + d["name"]: d["content"] for d in self.documents.values()}


@pytest.fixture
def data(tmp_path):
    (tmp_path / "geometry").mkdir()
    (tmp_path / "twin").mkdir()
    (tmp_path / "geometry" / "a.glb").write_bytes(b"glTF-geometry-a")
    (tmp_path / "geometry" / "b.glb").write_bytes(b"glTF-b")
    (tmp_path / "geometry" / "a_ids.json").write_text("[]")  # an importer file the viewer never asks for
    (tmp_path / "twin" / "rooms_model.json").write_text('{"rooms": []}')
    (tmp_path / "twin" / "viewer_model.json").write_text(json.dumps({
        "geometryFile": "/data/geometry/a.glb",
        "geometrySets": [{"url": "/data/geometry/a.glb"}, {"url": "/data/geometry/b.glb"}],
    }))
    return tmp_path


def client(server, sleeps=None):
    return pub.Client("https://drive.example", "tok", server, (sleeps if sleeps is not None else []).append)


def run(server, data):
    c = client(server)
    return pub.publish(c, pub.find_project(c, "Test"), pub.plan(data))


def test_plan_is_what_the_viewer_loads_with_the_bundle_last(data):
    assert [f.path for f in pub.plan(data)] == [
        "geometry/a.glb", "geometry/b.glb", "twin/rooms_model.json", "twin/viewer_model.json"]


def test_a_missing_glb_is_refused_before_anything_is_sent(data):
    (data / "geometry" / "b.glb").unlink()
    with pytest.raises(pub.PublishError, match="geometry/b.glb"):
        pub.plan(data)


@pytest.mark.parametrize("url", ["/data/../secret.txt", "/data/geometry/x/y.glb", "C:/x.glb", "/data/geometry/.."])
def test_a_path_outside_the_bundle_is_refused(data, url):
    (data / "twin" / "viewer_model.json").write_text(json.dumps({"geometrySets": [{"url": url}]}))
    with pytest.raises(pub.PublishError, match="outside"):
        pub.plan(data)


@pytest.mark.parametrize("protocol", ["http-chunk", "s3-multipart"])
def test_first_publish_puts_every_file_in_place(data, protocol):
    server = Server(protocol)
    assert len(run(server, data).uploaded) == 4
    tree = server.tree()
    assert set(tree) == {".twin/_fm/geometry/a.glb", ".twin/_fm/geometry/b.glb",
                         ".twin/_fm/twin/rooms_model.json", ".twin/_fm/twin/viewer_model.json"}
    assert tree[".twin/_fm/geometry/a.glb"] == b"glTF-geometry-a"


def test_publishing_again_sends_only_what_changed_as_a_new_version(data):
    server = Server()
    run(server, data)
    assert run(server, data).uploaded == []
    (data / "geometry" / "b.glb").write_bytes(b"glTF-b-second")
    assert run(server, data).uploaded == ["geometry/b.glb"]
    assert sorted(d["versions"] for d in server.documents.values()) == [1, 1, 1, 2]
    assert len(server.nodes) == 5  # root, .twin, _fm, geometry, twin


def test_a_document_whose_first_upload_never_finished_is_reused(data):
    server = Server()
    server.fail = {"/complete": [(500, "boom")]}
    with pytest.raises(pub.ApiError):
        run(server, data)
    assert server.aborted == ["s0"]
    run(server, data)
    assert len(server.documents) == 4


def test_a_newer_version_is_not_overwritten(data):
    server = Server()
    run(server, data)
    (data / "geometry" / "a.glb").write_bytes(b"glTF-mine")
    server.fail = {"/complete": [(412, "version_conflict")]}
    with pytest.raises(pub.PublishError, match="nothing was overwritten"):
        run(server, data)
    assert server.tree()[".twin/_fm/geometry/a.glb"] == b"glTF-geometry-a"


def test_a_folder_made_by_another_publisher_is_used(data):
    server = Server()

    class Race(list):
        def pop(self, index):
            server.nodes["theirs"] = {"id": "theirs", "name": ".Twin", "type": "PHYSICAL_FOLDER", "parent": "root"}
            return super().pop(index)

    server.fail = {"POST /api/v1/nodes": Race([(409, "node_name_conflict")])}
    run(server, data)
    assert [n["id"] for n in server.nodes.values() if n["parent"] == "root"] == ["theirs"]


def test_a_part_is_sent_again_after_a_passing_failure(data):
    server, sleeps = Server(), []
    server.fail = {"/chunks/1": [(503, "busy"), pub.NetworkError("reset")]}
    pub.publish(client(server, sleeps), PROJECT, pub.plan(data))
    assert sleeps == [1, 4]


def test_a_refusal_is_not_retried(data):
    server, sleeps = Server(), []
    server.fail = {"/chunks/1": [(403, "denied")]}
    with pytest.raises(pub.ApiError, match="denied"):
        pub.publish(client(server, sleeps), PROJECT, pub.plan(data))
    assert sleeps == []


def test_an_archived_project_says_so(data):
    server = Server()
    server.fail = {"POST /api/v1/nodes": [(409, "project_archived")]}
    with pytest.raises(pub.PublishError, match="archived"):
        run(server, data)


def test_read_only_and_ambiguous_projects_are_refused():
    with pytest.raises(pub.PublishError, match="read-only"):
        pub.find_project(client(Server(project={**PROJECT, "readOnly": True})), "Test")
    twins = Server()
    twins.projects = [PROJECT, {**PROJECT, "projectId": "p2"}]
    with pytest.raises(pub.PublishError, match="project id"):
        pub.find_project(client(twins), "Test")
    assert pub.find_project(client(twins), "p2")["projectId"] == "p2"


@pytest.mark.parametrize("server", ["http://drive.example", "https://u@drive.example", "https://drive.example/x"])
def test_only_an_https_origin_gets_the_token(server):
    with pytest.raises(pub.PublishError):
        pub.Client(server, "tok")


def test_the_idempotency_key_is_ascii_for_a_korean_name():
    key = pub.document_key("p" * 36, "f" * 36, "공장 1층.glb")
    assert key.isascii() and len(key) <= 128
    assert key == pub.document_key("p" * 36, "f" * 36, "공장 1층.glb")


# ---- LUXData packages into .twin/_luxdata/<id> ----------------------------------------


@pytest.fixture
def package(tmp_path):
    folder = tmp_path / "pkg"
    files = {"dataset/dataset.json": b'{"dataset_id": "d"}', "scenes/e01.usdc": b"PXR-USDC",
             "runs/ep/frames/00000.npz": b"npz"}
    entries = []
    for path, content in files.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_bytes(content)
        entries.append({"path": path, "role": "x", "size": len(content), "sha256": hashlib.sha256(content).hexdigest()})
    (folder / "package.json").write_text(json.dumps(
        {"format": "luxdata-package", "package_id": "test-e01", "files": entries}))
    return folder


def test_a_package_goes_into_its_own_folder_at_every_depth_with_the_manifest_last(package):
    package_id, files = pub.plan_package(package)
    assert package_id == "test-e01"
    assert [f.path for f in files][-1] == "package.json"
    server = Server()
    c = client(server)
    result = pub.publish(c, pub.find_project(c, "Test"), files, target=f"{pub.PACKAGES_FOLDER}/{package_id}")
    assert result.uploaded[-1] == "package.json"
    assert set(server.tree()) == {
        ".twin/_luxdata/test-e01/package.json", ".twin/_luxdata/test-e01/dataset/dataset.json",
        ".twin/_luxdata/test-e01/scenes/e01.usdc", ".twin/_luxdata/test-e01/runs/ep/frames/00000.npz"}


def test_a_package_file_changed_after_packaging_is_refused(package):
    (package / "scenes" / "e01.usdc").write_bytes(b"edited")
    with pytest.raises(pub.PublishError, match="scenes/e01.usdc is not the file the manifest lists"):
        pub.plan_package(package)


def test_a_package_file_that_is_missing_is_refused(package):
    (package / "dataset" / "dataset.json").unlink()
    with pytest.raises(pub.PublishError, match="dataset/dataset.json is missing"):
        pub.plan_package(package)


@pytest.mark.parametrize("path", ["../x", "a//b", "C:/x", "package.json", "a\\b"])
def test_a_package_path_outside_its_folder_is_refused(package, path):
    manifest = json.loads((package / "package.json").read_text())
    manifest["files"].append({"path": path, "size": 1, "sha256": "0"})
    (package / "package.json").write_text(json.dumps(manifest))
    with pytest.raises(pub.PublishError, match="outside the package"):
        pub.plan_package(package)


@pytest.mark.parametrize("changes", [{"format": "other"}, {"package_id": "../up"}, {"files": []}])
def test_a_manifest_that_is_not_a_package_is_refused(package, changes):
    manifest = json.loads((package / "package.json").read_text())
    (package / "package.json").write_text(json.dumps({**manifest, **changes}))
    with pytest.raises(pub.PublishError):
        pub.plan_package(package)
