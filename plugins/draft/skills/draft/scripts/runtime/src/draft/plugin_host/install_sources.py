"""读取固定来源中的三份签名材料，不运行待安装的包。"""

from __future__ import annotations

import base64
import binascii
import gzip
import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import cast
from urllib.parse import quote, urlsplit

from draft.errors import DraftError
from draft.plugin_host.contracts import MAX_MODULE

DEFAULT_REGISTRY = "https://registry.npmjs.org"
_OID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_NPM = re.compile(
    r"((?:@[a-z0-9._-]+/)?[a-z0-9._-]+)@"
    r"((?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
    r"(?:-[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*)?)"
)
_FILE_LIMITS = {"manifest.json": 65536, "module.wasm": MAX_MODULE, "signature.ed25519": 64}
_ARCHIVE_MAX = 16 * 1024 * 1024
_TAR_MAX = 32 * 1024 * 1024
_TIMEOUT = 30


@dataclass(frozen=True)
class RemoteSource:
    kind: str
    location: str
    revision: str
    subdir: str = ""

    @classmethod
    def git(cls, location: str, revision: str, subdir: str, cwd: Path) -> RemoteSource:
        if location.startswith(("./", "../", "/")):
            location = str((cwd / location).resolve())
        else:
            _origin(location, loopback_http=False)
        if len(revision) > 256 or not (_OID.fullmatch(revision) or _valid_tag(revision)):
            raise DraftError("plugin.source_invalid")
        if subdir:
            _relative(subdir)
        if len(location) > 2048 or len(subdir) > 512:
            raise DraftError("plugin.source_invalid")
        return cls("git", location, revision, subdir)

    @classmethod
    def npm(cls, registry: str, selection: str) -> RemoteSource:
        if len(selection) > 260 or not _NPM.fullmatch(selection) or len(registry) > 2048:
            raise DraftError("plugin.source_invalid")
        _origin(registry)
        return cls("npm", registry.rstrip("/"), selection)

    def resolve(self) -> dict[str, str]:
        if self.kind == "git":
            return {"commit": _resolve_git(self)}
        return _resolve_npm(self)

    def read(self, resolved: dict[str, str]) -> tuple[bytes, bytes, bytes]:
        if self.kind == "git":
            commit = resolved.get("commit", "")
            if set(resolved) != {"commit"} or not _OID.fullmatch(commit):
                raise DraftError("plugin.state_invalid")
            files = _read_git(self, commit)
        else:
            if set(resolved) != {"tarball", "sha512"}:
                raise DraftError("plugin.state_invalid")
            if _origin(resolved["tarball"]) != _origin(self.location):
                raise DraftError("plugin.source_invalid")
            archive = _get(resolved["tarball"], _ARCHIVE_MAX)
            if hashlib.sha512(archive).hexdigest() != resolved["sha512"]:
                raise DraftError("plugin.source_integrity_invalid")
            files = _read_tar(archive)
        return files["manifest.json"], files["module.wasm"], files["signature.ed25519"]


def _origin(url: str, *, loopback_http: bool = True) -> tuple[str, str, int]:
    if len(url) > 4096 or any(ord(char) <= 32 or char == "\\" for char in url):
        raise DraftError("plugin.source_invalid")
    try:
        parts = urlsplit(url)
        host = parts.hostname
        if (
            not host
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
            or parts.scheme not in ("https", "http")
            or (parts.scheme == "http" and not (loopback_http and host in ("127.0.0.1", "::1")))
        ):
            raise ValueError("invalid repository origin")
        return parts.scheme, host, parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError as error:
        raise DraftError("plugin.source_invalid") from error


def _relative(path: str) -> None:
    if (
        not path
        or any(ord(char) < 32 or char in "\\:" for char in path)
        or any(item in ("", ".", "..") for item in path.split("/"))
    ):
        raise DraftError("plugin.source_invalid")


def _valid_tag(tag: str) -> bool:
    tag = tag.removeprefix("refs/tags/")
    return bool(
        re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", tag)
        and ".." not in tag
        and all(
            piece and not piece.startswith(".") and not piece.endswith(".lock")
            for piece in tag.split("/")
        )
        and not tag.endswith(".")
    )


def _git(cwd: Path, *args: str) -> bytes:
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
        GIT_ALLOW_PROTOCOL="https:file",
    )
    try:
        return subprocess.run(
            [
                "git",
                "-c",
                "core.hooksPath=" + os.devnull,
                "-c",
                "http.followRedirects=false",
                "-c",
                "credential.helper=",
                *args,
            ],
            cwd=cwd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            check=True,
            timeout=_TIMEOUT,
        ).stdout
    except (OSError, subprocess.SubprocessError) as error:
        raise DraftError("plugin.source_unavailable") from error


def _resolve_git(source: RemoteSource) -> str:
    if _OID.fullmatch(source.revision):
        return source.revision
    tag = "refs/tags/" + source.revision.removeprefix("refs/tags/")
    output = _git(
        Path(tempfile.gettempdir()),
        "ls-remote",
        "--exit-code",
        "--tags",
        "--",
        source.location,
        tag,
        tag + "^{}",
    )
    # An annotated tag advertises both its object and the peeled commit.
    refs: dict[bytes, str] = {}
    try:
        for row in output.splitlines():
            raw, name = row.split(b"\t", 1)
            sha = raw.decode("ascii")
            if name not in (tag.encode(), (tag + "^{}").encode()) or not _OID.fullmatch(sha):
                raise ValueError("unexpected Git ref")
            if name in refs:
                raise ValueError("duplicate Git ref")
            refs[name] = sha
        return refs.get((tag + "^{}").encode()) or refs[tag.encode()]
    except (ValueError, KeyError) as error:
        raise DraftError("plugin.source_unavailable") from error


def _read_git(source: RemoteSource, commit: str) -> dict[str, bytes]:
    with tempfile.TemporaryDirectory(prefix="draft-git-") as directory:
        cwd = Path(directory)
        options = ("--object-format=sha256",) if len(commit) == 64 else ()
        _git(cwd, "init", "--bare", "--template=", *options)
        _git(
            cwd,
            "fetch",
            "--no-tags",
            "--no-recurse-submodules",
            "--no-auto-gc",
            "--depth=1",
            "--filter=blob:none",
            "--",
            source.location,
            commit,
        )
        if _git(cwd, "cat-file", "-t", commit).strip() != b"commit":
            raise DraftError("plugin.source_invalid")
        files: dict[str, bytes] = {}
        for name, limit in _FILE_LIMITS.items():
            path = f"{source.subdir}/{name}" if source.subdir else name
            found = _git(cwd, "--literal-pathspecs", "ls-tree", "-z", commit, "--", path)
            if not found:
                raise DraftError("plugin.source_package_missing")
            header, separator, filename = found.partition(b"\t")
            mode, _, raw = header.partition(b" blob ")
            if (
                not separator
                or filename != path.encode() + b"\0"
                or mode not in (b"100644", b"100755")
            ):
                raise DraftError("plugin.source_invalid")
            blob = raw.decode("ascii")
            if not _OID.fullmatch(blob) or int(_git(cwd, "cat-file", "-s", blob)) > limit:
                raise DraftError("plugin.source_invalid")
            body = _git(cwd, "cat-file", "blob", blob)
            if len(body) > limit:
                raise DraftError("plugin.source_invalid")
            files[name] = body
        return files


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(  # pyright: ignore[reportIncompatibleMethodOverride]
        self,
        req: urllib.request.Request,
        fp: object,
        code: int,
        msg: str,
        headers: object,
        newurl: str,
    ) -> None:
        return None


def _get(url: str, limit: int) -> bytes:
    _origin(url)
    try:
        with urllib.request.build_opener(_NoRedirect()).open(url, timeout=_TIMEOUT) as response:
            data = cast(bytes, response.read(limit + 1))
    except (OSError, ValueError) as error:
        raise DraftError("plugin.source_unavailable") from error
    if len(data) > limit:
        raise DraftError("plugin.source_invalid")
    return data


def _resolve_npm(source: RemoteSource) -> dict[str, str]:
    selection = _NPM.fullmatch(source.revision)
    assert selection is not None
    name, version = selection.groups()
    data = _get(f"{source.location}/{quote(name, safe='@')}/{version}", 1024 * 1024)
    try:
        value = cast(dict[str, object], json.loads(data))
        if value["name"] != name or value["version"] != version:
            raise ValueError("registry response doesn't match the request")
        dist = cast(dict[str, str], value["dist"])
        tarball = dist["tarball"]
        signature = next(item for item in dist["integrity"].split() if item.startswith("sha512-"))
        decoded = base64.b64decode(signature.removeprefix("sha512-"), validate=True)
        if len(decoded) != 64 or _origin(tarball) != _origin(source.location):
            raise ValueError("invalid distribution integrity or origin")
    except (
        KeyError,
        AttributeError,
        TypeError,
        ValueError,
        StopIteration,
        binascii.Error,
        RecursionError,
    ) as error:
        raise DraftError("plugin.source_invalid") from error
    return {"tarball": tarball, "sha512": decoded.hex()}


def _read_tar(archive: bytes) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(archive)) as compressed:
            data = compressed.read(_TAR_MAX + 1)
        if len(data) > _TAR_MAX:
            raise DraftError("plugin.source_invalid")
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as container:
            seen: set[str] = set()
            for member in container:
                name = member.name
                _relative(name)
                if len(seen) >= 1024 or name in seen or not (member.isfile() or member.isdir()):
                    raise DraftError("plugin.source_invalid")
                seen.add(name)
                relative = PurePosixPath(name)
                if relative.parts[0] != "package":
                    raise DraftError("plugin.source_invalid")
                if len(relative.parts) != 2 or relative.name not in _FILE_LIMITS:
                    continue
                if not member.isfile() or member.size > _FILE_LIMITS[relative.name]:
                    raise DraftError("plugin.source_invalid")
                entry = container.extractfile(member)
                if entry is None:
                    raise DraftError("plugin.source_invalid")
                with entry:
                    files[relative.name] = entry.read()
    except (OSError, EOFError, ValueError, tarfile.TarError) as error:
        raise DraftError("plugin.source_invalid") from error
    if files.keys() != _FILE_LIMITS.keys():
        raise DraftError("plugin.source_package_missing")
    return files
