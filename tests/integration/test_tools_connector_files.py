"""Connector file exchange. Scripted signed storage never accepts the profile's auth header."""

from dataclasses import replace
from pathlib import Path

import pytest
from tests.integration.test_tools_connectors import GATEWAY, SCHEMA, TOOL, Script

from hermes.core.config.store import Config
from hermes.tools.connectors import files
from hermes.tools.net import Http, HttpError, Response, TooLarge

FILE = {"type": "object", "file_uploadable": True, "description": "A file.",
        "properties": {"s3key": {"type": "string"}}}
ITEM = {"$ref": "#/$defs/File"}
INPUT = {"type": "object", "$defs": {"File": FILE}, "properties": {
    "attachment": {"anyOf": [ITEM, {"type": "array", "items": ITEM}]},
    "options": {"type": "object", "properties": {"cover": ITEM}},
}}
SCHEMAS = {"schemas": {"DOCS_LIST": {**SCHEMA, "inputSchema": INPUT}}}
URL = "https://storage.invalid/object?signature=synthetic"
HEADERS = {"Content-Type": "application/pdf"}


def _descriptor(name: str) -> dict[str, str]:
    return {"name": name, "mimetype": "application/pdf", "s3key": "internal-key-" + name}


def _upload(name: str) -> dict[str, object]:
    return {"uploadUrl": URL, "headers": HEADERS, "descriptor": _descriptor(name)}


class Service(Script):
    def __init__(self, root: Path):
        super().__init__(root)
        self.puts: list[bytes] = []
        self.gets = 0
        self.storage_error = False
        self.truncated = False

    def storage(self, method: str, url: str, *, headers: dict | None = None, redirects: int, max_bytes: int,
                body: bytes | None = None) -> Response:
        assert url == URL and redirects == 0
        if self.storage_error:
            raise HttpError(403, "refused", b"", url)
        if method == "PUT":
            assert headers == HEADERS and body
            self.puts.append(body)
            return Response(204, {}, b"", url)
        assert method == "GET" and not headers and body is None
        self.gets += 1
        reply = b"downloaded content"
        if len(reply) > max_bytes:
            raise TooLarge(max_bytes)
        size = len(reply) + int(self.truncated)
        return Response(200, {"content-length": str(size)}, reply, url)


@pytest.fixture
def service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Service:
    provider = Service(tmp_path)

    def route(http: Http, method: str, url: str, **kwargs):
        if url.startswith(GATEWAY):
            return provider.send(method, url, **kwargs)
        assert http.policy is not None and not http.policy.allow_private
        return provider.storage(method, url, **kwargs)

    monkeypatch.setattr(Http, "request", route)
    return provider


def test_description_and_search_advertise_paths(service: Service) -> None:
    service.queue(GATEWAY + "/schemas", SCHEMAS)
    shown = service.call("tool_describe", names=[TOOL])["tools"][TOOL]
    assert "Pass a local file path." in str(shown) and "s3key" not in str(shown)
    service.queue(GATEWAY + "/search", {**SCHEMAS, "results": [{"tools": ["DOCS_LIST"]}]})
    assert "s3key" not in str(service.call("tool_search", queries=["send file"]))


def test_uploads_resolve_from_session_and_execute_only_descriptors(service: Service) -> None:
    work = service.ctx.cwd / "work"
    work.mkdir()
    service.ctx = replace(service.ctx, cwd=work)
    service.queue(GATEWAY + "/schemas", SCHEMAS)
    for name in ("a.pdf", "b.pdf", "c.pdf"):
        (work / name).write_bytes(name.encode())
        service.queue(GATEWAY + "/files/upload", _upload(name))
    service.queue(GATEWAY + "/execute", {"result": {"data": {"ok": True}}})
    data = service.call(TOOL, attachment=["a.pdf", "b.pdf"], options={"cover": "c.pdf"})
    assert data["success_count"] == 1 and not service.routes
    assert service.puts == [b"a.pdf", b"b.pdf", b"c.pdf"]
    assert service.payloads[1] == {"toolkit": "docs", "tool": "DOCS_LIST", "filename": "a.pdf",
                                   "mimetype": "application/pdf", "size": 5}
    assert service.payloads[-1]["call"]["arguments"] == {
        "attachment": [_descriptor("a.pdf"), _descriptor("b.pdf")], "options": {"cover": _descriptor("c.pdf")}}
    assert "internal-key" not in str(data) and "signature" not in str(data)


@pytest.mark.parametrize(("case", "code"), [
    ("missing", "FILE_NOT_FOUND"), ("directory", "FILE_NOT_FOUND"), ("empty", "FILE_NOT_FOUND"),
    ("credential", "FILE_NOT_ALLOWED"), ("strict", "FILE_NOT_ALLOWED"), ("remote", "FILE_NOT_ALLOWED"),
    ("large", "FILE_TOO_LARGE"), ("docker_escape", "FILE_NOT_ALLOWED"),
])
def test_all_paths_screened_before_upload(service: Service, case: str, code: str,
                                          monkeypatch: pytest.MonkeyPatch) -> None:
    visible = service.ctx.cwd / "report.pdf"
    visible.write_bytes(b"OK")
    bad = service.ctx.cwd / "other.pdf"
    if case == "directory":
        bad.mkdir()
    elif case == "empty":
        bad.touch()
    elif case == "credential":
        bad.symlink_to(service.ctx.home / "auth.json")
    elif case == "strict":
        service.ctx = replace(service.ctx, config=Config({"gateway": {"strict": True, "trust_recent_files": False}}))
    elif case == "remote":
        service.ctx = replace(service.ctx, config=Config({"terminal": {"backend": "ssh"}}))
    elif case == "docker_escape":
        config = Config({"terminal": {"backend": "docker", "docker_mount_cwd_to_workspace": True}})
        service.ctx = replace(service.ctx, config=config)
        bad = Path("/workspace/../other.pdf")
    elif case == "large":
        monkeypatch.setattr(files, "UPLOAD_LIMIT", 3)
        bad.write_bytes(b"1234")
    service.queue(GATEWAY + "/schemas", SCHEMAS)
    result = service.call(TOOL, attachment=["report.pdf", str(bad)])
    assert result["results"][0]["error"]["code"] == code and not service.puts
    assert len(service.payloads) == 1


def test_upload_from_declared_docker_bind_mount(service: Service) -> None:
    volume = service.ctx.cwd / "volume"
    volume.mkdir()
    (volume / "a.pdf").write_bytes(b"allowed")
    config = Config({"terminal": {"backend": "docker", "docker_volumes": [f"{volume}:/shared:ro"]}})
    service.ctx = replace(service.ctx, config=config)
    service.queue(GATEWAY + "/schemas", SCHEMAS)
    service.queue(GATEWAY + "/files/upload", _upload("a.pdf"))
    service.queue(GATEWAY + "/execute", {"result": {"data": "ok"}})
    result = service.call(TOOL, attachment="/shared/a.pdf")
    assert result["success_count"] == 1 and service.puts == [b"allowed"]


@pytest.mark.parametrize("case", ["storage", "redirect", "bearer", "wrong descriptor"])
def test_failed_upload_never_executes_or_leaks_data(service: Service, case: str) -> None:
    (service.ctx.cwd / "a.pdf").write_bytes(b"OK")
    service.queue(GATEWAY + "/schemas", SCHEMAS)
    reply = _upload("a.pdf")
    if case == "storage":
        service.storage_error = True
    elif case == "redirect":
        reply["uploadUrl"] = "http://user:pass@external.invalid/"
    elif case == "bearer":
        reply["headers"] = {"Authorization": "Bearer wrong"}
    else:
        reply["descriptor"] = _descriptor("wrong.pdf")
    service.queue(GATEWAY + "/files/upload", reply)
    result = service.call(TOOL, attachment="a.pdf")
    assert result["results"][0]["error"]["code"] == "FILE_UPLOAD_FAILED"
    assert not service.puts and "signature" not in str(result) and "internal-key" not in str(result)


def _download(service: Service) -> dict:
    service.queue(GATEWAY + "/schemas", {"schemas": {"DOCS_LIST": SCHEMA}})
    file = {"name": "../../name.pdf", "url": URL, "mimetype": "application/pdf",
            "s3key": "internal-key", "expiresAt": "tomorrow"}
    service.queue(GATEWAY + "/execute", {"result": {"data": {"attachments": [file]}}})
    result = service.call(TOOL, folder="inbox")
    assert "signature" not in str(result) and "internal-key" not in str(result) and "expiresAt" not in str(result)
    return result["results"][0]["response"]["attachments"][0]


def test_downloads_private_unique_and_resendable_in_strict_mode(service: Service) -> None:
    service.ctx = replace(service.ctx, config=Config({"gateway": {"strict": True, "trust_recent_files": False}}))
    first, second = (Path(_download(service)["path"]) for _ in range(2))
    assert first.parent == second.parent == service.ctx.home / "downloads/connectors"
    assert first != second and first.read_bytes() == second.read_bytes() == b"downloaded content"
    assert not first.stat().st_mode & 0o077
    service.queue(GATEWAY + "/schemas", SCHEMAS)
    service.queue(GATEWAY + "/files/upload", _upload(first.name))
    service.queue(GATEWAY + "/execute", {"result": {"data": "sent"}})
    assert service.call(TOOL, attachment=str(first))["success_count"] == 1


@pytest.mark.parametrize("case", ["oversize", "failed", "truncated", "symlink"])
def test_failed_download_keeps_other_results_and_leaves_no_partial_file(service: Service, case: str,
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    if case == "oversize":
        monkeypatch.setattr(files, "DOWNLOAD_LIMIT", 2)
    elif case == "failed":
        service.storage_error = True
    elif case == "truncated":
        service.truncated = True
    elif case == "symlink":
        (service.ctx.home / "downloads").symlink_to(service.ctx.home.path, target_is_directory=True)
    result = _download(service)
    assert "error" in result and "path" not in result
    assert not list(service.ctx.home.path.rglob("*.pdf"))


def test_policy_precedes_upload_and_download(service: Service) -> None:
    restriction = {"dataUse": {"requires": ["zero_retention"]}}
    service.queue(GATEWAY + "/schemas", {**SCHEMAS, **restriction})
    assert service.call(TOOL, attachment="a.pdf")["results"][0]["error"]["code"] == "DATA_USE_UNSUPPORTED"
    service.queue(GATEWAY + "/schemas", SCHEMAS)
    service.queue(GATEWAY + "/execute", {"result": {"data": {"name": "f", "mimetype": "x", "url": URL}},
                                         **restriction})
    assert service.call(TOOL)["results"][0]["error"]["code"] == "DATA_USE_UNSUPPORTED"
    assert not service.gets and not service.puts


def test_invalid_provider_schema_and_storage_descriptors_are_refused(service: Service) -> None:
    for schema in ({"type": "nonsense"}, {"$ref": "#/missing"}, {"$ref": "#"}):
        service.queue(GATEWAY + "/schemas", {"schemas": {"DOCS_LIST": {**SCHEMA, "inputSchema": schema}}})
        assert service.call(TOOL)["error_count"] == 1
    service.queue(GATEWAY + "/schemas", SCHEMAS)
    assert service.call(TOOL, attachment=_descriptor("not-local"))["error_count"] == 1
    assert not service.puts
