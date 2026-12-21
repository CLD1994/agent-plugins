"""真实 CLI 安装三种运输格式中的同一签名插件。"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import threading
import uuid
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from tests.integration.plugin_support import FIXTURE, cli, result


def _args(root: Path, request: str, key: Path, *source: str) -> tuple[str, ...]:
    return (
        "plugin",
        "install",
        *source,
        "--install-id",
        request,
        "--publisher-key",
        str(key),
        "--root",
        str(root),
        "--experimental",
    )


def _receipt(root: Path, request: str) -> tuple[str, ...]:
    return ("plugin", "install-receipt", request, "--root", str(root), "--experimental")


def _git(repo: Path, *args: str) -> str:
    p = subprocess.run(
        ["git", "-c", "user.email=fixture@example.invalid", "-c", "user.name=Fixture", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    return p.stdout.strip()


def _archive(package: Path) -> bytes:
    data = io.BytesIO()
    with tarfile.open(mode="w:gz", fileobj=data) as tar:
        for name in ("manifest.json", "module.wasm", "signature.ed25519"):
            tar.add(package / name, arcname=f"package/{name}", recursive=False)
    return data.getvalue()


@pytest.fixture
def registry_server() -> Iterator[tuple[str, dict[str, bytes], list[str]]]:
    responses: dict[str, bytes] = {}
    requests: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requests.append(self.path)
            if self.path not in responses:
                self.send_error(404)
                return
            value = responses[self.path]
            self.send_response(200)
            self.send_header("Content-Length", str(len(value)))
            self.end_headers()
            self.wfile.write(value)

        def log_message(self, format: str, *args: object) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", responses, requests
        finally:
            server.shutdown()
            thread.join(5)


@pytest.fixture
def bundle(tmp_path: Path, request: pytest.FixtureRequest) -> tuple[Path, Path, Path, Path]:
    if getattr(request, "param", False):
        request.getfixturevalue("formal_plugin_packages")
    root = tmp_path / "wiki"
    result(tmp_path, "init", str(root), "--experimental-yaml")
    package = tmp_path / "test-package"
    subprocess.run(
        [sys.executable, str(FIXTURE / "build.py"), str(package)],
        check=True,
        capture_output=True,
        timeout=10,
    )
    key = package / "publisher.pub"
    repo = tmp_path / "git"
    repo.mkdir()
    _git(repo, "init")
    dest = repo / "dist"
    dest.mkdir()
    for name in ("manifest.json", "module.wasm", "signature.ed25519"):
        shutil.copyfile(package / name, dest / name)
    _git(repo, "add", "dist")
    _git(repo, "commit", "-m", "Publish an ordinary signed fixture")
    _git(repo, "tag", "-a", "v1", "-m", "v1")
    return root, package, key, repo


def _npm(responses: dict[str, bytes], origin: str, archive: bytes) -> None:
    sha = base64.b64encode(hashlib.sha512(archive).digest()).decode("ascii")
    responses["/sample/1.0.0"] = json.dumps(
        {
            "name": "sample",
            "version": "1.0.0",
            "dist": {"tarball": f"{origin}/sample.tgz", "integrity": "sha512-" + sha},
        }
    ).encode()
    responses["/sample.tgz"] = archive


@pytest.mark.parametrize("bundle", [False, True], ids=["experimental", "formal"], indirect=True)
def test_three_sources_share_signed_identity_without_enabling_or_running(
    tmp_path: Path,
    bundle: tuple[Path, Path, Path, Path],
    registry_server: tuple[str, dict[str, bytes], list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, package, key, repo = bundle
    origin, responses, requests = registry_server
    _npm(responses, origin, _archive(package))
    local_id, git_id, npm_id = (uuid.uuid4().hex for _ in range(3))
    local = result(tmp_path, *_args(root, local_id, key, str(package)), no_wasm=True)
    git = result(
        tmp_path,
        *_args(root, git_id, key, "--git", str(repo), "--ref", "v1", "--subdir", "dist"),
        no_wasm=True,
    )
    assert git["source"]["commit"] == _git(repo, "rev-parse", "HEAD")
    monkeypatch.setenv("PATH", str(tmp_path / "no-external-tools"))
    npm_args = _args(root, npm_id, key, "--npm", "sample@1.0.0", "--registry", origin)
    npm = result(tmp_path, *npm_args, no_wasm=True)
    assert [x["source"]["kind"] for x in (local, git, npm)] == ["local", "git", "npm"]
    assert local["digest"] == git["digest"] == npm["digest"]
    assert local["plugin_id"] == git["plugin_id"] == npm["plugin_id"]
    assert requests == ["/sample/1.0.0", "/sample.tgz"]
    assert result(tmp_path, *_receipt(root, npm_id), no_wasm=True) == npm
    assert result(tmp_path, *npm_args, no_wasm=True) == npm
    assert requests == ["/sample/1.0.0", "/sample.tgz"]
    formal = os.environ.get("DRAFT_TEST_FORMAL_PACKAGES") == "1"
    if formal:
        for expected in (local, git, npm):
            receipt = result(
                tmp_path,
                "plugin",
                "install-receipt",
                expected["install_id"],
                "--root",
                str(root),
                no_wasm=True,
            )
            assert receipt == {
                field: expected[field]
                for field in ("install_id", "status", "source", "plugin_id", "digest")
            }
    channel = () if formal else ("--experimental",)
    commands = result(tmp_path, "plugin", "commands", "--root", str(root), *channel, no_wasm=True)
    assert commands["commands"] and all(not x["enabled"] for x in commands["commands"])


def test_interrupted_tag_uses_the_original_commit_after_tag_changes(
    tmp_path: Path,
    bundle: tuple[Path, Path, Path, Path],
) -> None:
    root, _, key, repo = bundle
    request = uuid.uuid4().hex
    old = _git(repo, "rev-parse", "HEAD")
    args = _args(root, request, key, "--git", str(repo), "--ref", "v1", "--subdir", "dist")
    stopped = cli(
        tmp_path,
        *args,
        no_wasm=True,
        guard="""
import os
from draft.plugin_host.install_sources import RemoteSource
def interrupted(*args): os._exit(89)
RemoteSource.read = interrupted
""",
    )
    assert stopped.returncode == 89
    pinned = result(tmp_path, *_receipt(root, request), no_wasm=True)
    assert pinned["status"] == "unconfirmed" and pinned["source"]["commit"] == old
    assert result(tmp_path, *_receipt(root, request)[:-1], no_wasm=True) == {
        "install_id": request,
        "status": "unconfirmed",
        "source": pinned["source"],
    }
    absent = cli(tmp_path, *_receipt(root, uuid.uuid4().hex)[:-1], no_wasm=True)
    assert absent.returncode != 0
    assert json.loads(absent.stdout) == {"error": {"code": "plugin.install_receipt_missing"}}
    _git(repo, "rm", "dist/manifest.json")
    _git(repo, "commit", "-m", "No prebuilt package")
    _git(repo, "tag", "-f", "v1")
    # The updated tag does not contain a working bundle. An unrelated request sees that value.
    missing = cli(
        tmp_path,
        *_args(root, uuid.uuid4().hex, key, "--git", str(repo), "--ref", "v1", "--subdir", "dist"),
        no_wasm=True,
    )
    assert json.loads(missing.stdout)["error"]["code"] == "plugin.source_package_missing"
    finished = result(tmp_path, *args, no_wasm=True)
    assert finished["source"]["commit"] == old
    assert result(tmp_path, *_receipt(root, request), no_wasm=True) == finished


def test_corruption_or_different_source_cannot_replace_pinned_request(
    tmp_path: Path,
    bundle: tuple[Path, Path, Path, Path],
    registry_server: tuple[str, dict[str, bytes], list[str]],
) -> None:
    root, package, key, _ = bundle
    origin, responses, requests = registry_server
    _npm(responses, origin, _archive(package))
    responses["/sample.tgz"] = b"ordinary corrupted download"
    request = uuid.uuid4().hex
    args = _args(root, request, key, "--npm", "sample@1.0.0", "--registry", origin)
    invalid = cli(tmp_path, *args, no_wasm=True)
    assert json.loads(invalid.stdout)["error"]["code"] == "plugin.source_integrity_invalid"
    assert result(tmp_path, *_receipt(root, request), no_wasm=True)["status"] == "unconfirmed"
    different = cli(tmp_path, *_args(root, request, key, str(package)), no_wasm=True)
    assert json.loads(different.stdout)["error"]["code"] == "plugin.install_request_changed"
    assert requests == ["/sample/1.0.0", "/sample.tgz"]


def test_receipt_survives_lost_install_response_without_fetching_again(
    tmp_path: Path, bundle: tuple[Path, Path, Path, Path]
) -> None:
    root, _, key, repo = bundle
    request = uuid.uuid4().hex
    args = _args(root, request, key, "--git", str(repo), "--ref", "v1", "--subdir", "dist")
    stopped = cli(
        tmp_path,
        *args,
        no_wasm=True,
        guard="""
import os
from draft.plugin_host import registry
original = registry.install_package
def interrupted(*args, **kwargs):
    original(*args, **kwargs)
    os._exit(89)
registry.install_package = interrupted
""",
    )
    assert stopped.returncode == 89 and not stopped.stdout
    repo.rename(tmp_path / "moved-repository")
    confirmed = result(tmp_path, *_receipt(root, request), no_wasm=True)
    assert confirmed["status"] == "installed"
    assert result(tmp_path, *_receipt(root, request)[:-1], no_wasm=True) == {
        "install_id": request,
        "status": "installed",
        "plugin_id": confirmed["plugin_id"],
        "digest": confirmed["digest"],
        "source": confirmed["source"],
    }
    assert result(tmp_path, *args, no_wasm=True) == confirmed


def test_bad_signature_and_wrong_expected_digest_leave_previous_installation(
    tmp_path: Path,
    bundle: tuple[Path, Path, Path, Path],
    registry_server: tuple[str, dict[str, bytes], list[str]],
) -> None:
    root, package, key, _ = bundle
    origin, responses, _ = registry_server
    installed = result(tmp_path, *_args(root, uuid.uuid4().hex, key, str(package)), no_wasm=True)
    declaration = json.loads((package / "manifest.json").read_text())
    declaration["version"] = "1.1.0"
    manifest = tmp_path / "upgrade.json"
    manifest.write_text(json.dumps(declaration))
    upgrade = tmp_path / "upgrade"
    subprocess.run(
        [sys.executable, str(FIXTURE / "build.py"), str(upgrade), "--manifest", str(manifest)],
        check=True,
        capture_output=True,
        timeout=10,
    )
    _npm(responses, origin, _archive(upgrade))
    wrong_key = tmp_path / "wrong.pub"
    wrong_key.write_bytes(bytes(reversed(key.read_bytes())))
    args = ("--npm", "sample@1.0.0", "--registry", origin, "--upgrade", "--expect-installed")
    wrong = cli(
        tmp_path,
        *_args(root, uuid.uuid4().hex, wrong_key, *args, installed["digest"]),
        no_wasm=True,
    )
    assert json.loads(wrong.stdout)["error"]["code"] == "plugin.signature_invalid"
    collision = cli(tmp_path, *_args(root, uuid.uuid4().hex, key, *args, "0" * 64), no_wasm=True)
    assert json.loads(collision.stdout)["error"]["code"] == "plugin.upgrade_unverified"
    ok = result(
        tmp_path, *_args(root, uuid.uuid4().hex, key, *args, installed["digest"]), no_wasm=True
    )
    assert ok["plugin_id"] == installed["plugin_id"] and ok["digest"] != installed["digest"]


def test_install_does_not_change_selected_wiki_after_normal_folder_replacement(
    tmp_path: Path,
    bundle: tuple[Path, Path, Path, Path],
) -> None:
    root, package, key, _ = bundle
    replacement = tmp_path / "other-wiki"
    result(tmp_path, "init", str(replacement), "--experimental-yaml")
    request = uuid.uuid4().hex
    # Both directories are ordinary registered test Wikis.
    swapped = cli(
        tmp_path,
        *_args(root, request, key, str(package)),
        no_wasm=True,
        guard=f"""
from pathlib import Path
from draft.plugin_host import registry
original = registry.install_package
def relocated(wiki, *args, **kwargs):
    wiki.rename(wiki.with_name("original-wiki"))
    Path({str(replacement)!r}).rename(wiki)
    return original(wiki, *args, **kwargs)
registry.install_package = relocated
""",
    )
    assert json.loads(swapped.stdout)["error"]["code"] == "plugin.root_scope_unverified"
    assert result(tmp_path, *_receipt(root, request), no_wasm=True)["status"] == "not_recorded"
    commands = result(
        tmp_path, "plugin", "commands", "--root", str(root), "--experimental", no_wasm=True
    )
    assert commands["commands"] == []


def test_git_install_stops_when_ordinary_workspace_exceeds_lowered_test_budget(
    tmp_path: Path,
    bundle: tuple[Path, Path, Path, Path],
) -> None:
    root, _, key, repo = bundle
    request = uuid.uuid4().hex
    args = _args(root, request, key, "--git", str(repo), "--ref", "v1", "--subdir", "dist")
    quota = cli(
        tmp_path,
        *args,
        no_wasm=True,
        guard=f"""
from pathlib import Path
import tempfile
from draft.plugin_host import install_sources
tempfile.tempdir = Path({str(tmp_path)!r})
install_sources._GIT_WORK_MAX = 128
""",
    )
    assert json.loads(quota.stdout)["error"]["code"] == "plugin.source_limit_exceeded"
    assert result(tmp_path, *_receipt(root, request), no_wasm=True)["status"] == "unconfirmed"
    assert list(tmp_path.glob("draft-git-*")) == []
    commands = result(
        tmp_path,
        "plugin",
        "commands",
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )
    assert commands["commands"] == []
    assert result(tmp_path, *args, no_wasm=True)["status"] == "installed"


def test_budget_expires_before_fetching_archive_when_resolution_has_used_it(
    tmp_path: Path,
    bundle: tuple[Path, Path, Path, Path],
    registry_server: tuple[str, dict[str, bytes], list[str]],
) -> None:
    root, package, key, _ = bundle
    origin, responses, requests = registry_server
    _npm(responses, origin, _archive(package))
    request = uuid.uuid4().hex
    args = _args(root, request, key, "--npm", "sample@1.0.0", "--registry", origin)
    stopped = cli(
        tmp_path,
        *args,
        no_wasm=True,
        guard="""
import time
from draft.plugin_host import install_sources
original = install_sources.RemoteSource.resolve
def completed_at_deadline(self):
    value = original(self)
    install_sources._DEADLINE.set(time.monotonic() - 1)
    return value
install_sources.RemoteSource.resolve = completed_at_deadline
""",
    )
    assert json.loads(stopped.stdout)["error"]["code"] == "plugin.source_timeout"
    assert requests == ["/sample/1.0.0"]
    assert result(tmp_path, *_receipt(root, request), no_wasm=True)["status"] == "unconfirmed"
    assert result(tmp_path, *args, no_wasm=True)["status"] == "installed"
    assert requests == ["/sample/1.0.0", "/sample.tgz"]
