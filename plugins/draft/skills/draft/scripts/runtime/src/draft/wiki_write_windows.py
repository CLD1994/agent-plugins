"""Single-page writes on local NTFS; synchronization is for cooperating Draft writers."""

from __future__ import annotations

import ctypes
import hashlib
import os
import re
import sys
import uuid
from collections.abc import Generator
from contextlib import ExitStack, contextmanager, suppress
from ctypes import wintypes as win
from dataclasses import dataclass
from pathlib import Path
from typing import Never

from draft.errors import DraftError

if sys.platform != "win32":
    raise ImportError("Native Windows Wiki writes require Windows")

_KERNEL = ctypes.WinDLL("kernel32", use_last_error=True)
_ADVAPI = ctypes.WinDLL("advapi32", use_last_error=True)

_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_READ_CONTROL = 0x00020000
_READ_ATTRIBUTES = 0x80
_SHARE_READ = 1
_SHARE_DELETE = 4
_CREATE_NEW = 1
_OPEN_EXISTING = 3
_OPEN_ALWAYS = 4
_OPEN_REPARSE = 0x00200000
_BACKUP_SEMANTICS = 0x02000000
_DIRECTORY = 0x10
_REPARSE = 0x400
_ARCHIVE = 0x20
_NORMAL = 0x80
_DISK = 1
_FIXED_DRIVE = 3
_INVALID_HANDLE = ctypes.c_void_p(-1).value
_FILE_NOT_FOUND = 2
_SHARING_VIOLATION = 32
_INSUFFICIENT_BUFFER = 122
_HANDLE_EOF = 38
# Owner, group, DACL and mandatory integrity label.
_SECURITY_INFO = 0x17
_BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³])$", re.I)


class _ByHandle(ctypes.Structure):
    _fields_ = [
        ("attributes", win.DWORD),
        ("created", win.FILETIME),
        ("accessed", win.FILETIME),
        ("modified", win.FILETIME),
        ("volume", win.DWORD),
        ("size_high", win.DWORD),
        ("size_low", win.DWORD),
        ("links", win.DWORD),
        ("index_high", win.DWORD),
        ("index_low", win.DWORD),
    ]


class _StreamInfo(ctypes.Structure):
    _fields_ = [("size", ctypes.c_longlong), ("name", win.WCHAR * 296)]


_KERNEL.CreateFileW.argtypes = [
    win.LPCWSTR,
    win.DWORD,
    win.DWORD,
    win.LPVOID,
    win.DWORD,
    win.DWORD,
    win.HANDLE,
]
_KERNEL.CreateFileW.restype = win.HANDLE
_KERNEL.CloseHandle.argtypes = [win.HANDLE]
_KERNEL.CloseHandle.restype = win.BOOL
_KERNEL.GetFileInformationByHandle.argtypes = [win.HANDLE, ctypes.POINTER(_ByHandle)]
_KERNEL.GetFileInformationByHandle.restype = win.BOOL
_KERNEL.GetFileType.argtypes = [win.HANDLE]
_KERNEL.GetFileType.restype = win.DWORD
_KERNEL.GetFinalPathNameByHandleW.argtypes = [win.HANDLE, win.LPWSTR, win.DWORD, win.DWORD]
_KERNEL.GetFinalPathNameByHandleW.restype = win.DWORD
_KERNEL.GetDriveTypeW.argtypes = [win.LPCWSTR]
_KERNEL.GetDriveTypeW.restype = win.UINT
_KERNEL.GetVolumeInformationW.argtypes = [
    win.LPCWSTR,
    win.LPWSTR,
    win.DWORD,
    win.LPDWORD,
    win.LPDWORD,
    win.LPDWORD,
    win.LPWSTR,
    win.DWORD,
]
_KERNEL.GetVolumeInformationW.restype = win.BOOL
_KERNEL.ReadFile.argtypes = [win.HANDLE, win.LPVOID, win.DWORD, win.LPDWORD, win.LPVOID]
_KERNEL.ReadFile.restype = win.BOOL
_KERNEL.WriteFile.argtypes = [win.HANDLE, win.LPCVOID, win.DWORD, win.LPDWORD, win.LPVOID]
_KERNEL.WriteFile.restype = win.BOOL
_KERNEL.FlushFileBuffers.argtypes = [win.HANDLE]
_KERNEL.FlushFileBuffers.restype = win.BOOL
_KERNEL.FindFirstStreamW.argtypes = [win.LPCWSTR, win.DWORD, ctypes.POINTER(_StreamInfo), win.DWORD]
_KERNEL.FindFirstStreamW.restype = win.HANDLE
_KERNEL.FindNextStreamW.argtypes = [win.HANDLE, ctypes.POINTER(_StreamInfo)]
_KERNEL.FindNextStreamW.restype = win.BOOL
_KERNEL.FindClose.argtypes = [win.HANDLE]
_KERNEL.FindClose.restype = win.BOOL
_ADVAPI.GetKernelObjectSecurity.argtypes = [
    win.HANDLE,
    win.DWORD,
    win.LPVOID,
    win.DWORD,
    win.LPDWORD,
]
_ADVAPI.GetKernelObjectSecurity.restype = win.BOOL


@dataclass(frozen=True)
class _Observation:
    identity: tuple[int, int, int]
    sha256: str
    security: bytes


def _raise_winerror() -> Never:
    raise ctypes.WinError(ctypes.get_last_error())


def _checked_name(part: str, path: Path) -> None:
    if (
        not part
        or part.endswith((".", " "))
        or _BAD_NAME.search(part)
        or _DEVICE.fullmatch(part.partition(".")[0].rstrip(" "))
    ):
        raise DraftError("wiki.write_path_unverified", path)


@contextmanager
def _open(
    path: Path,
    access: int,
    share: int,
    disposition: int = _OPEN_EXISTING,
    flags: int = _OPEN_REPARSE | _BACKUP_SEMANTICS,
) -> Generator[int]:
    handle = _KERNEL.CreateFileW(str(path), access, share, None, disposition, flags, None)
    if handle in (None, _INVALID_HANDLE):
        _raise_winerror()
    try:
        yield handle
    finally:
        _KERNEL.CloseHandle(handle)


def _info(
    handle: int, path: Path, *, directory: bool = False, exact_leaf: bool = False
) -> _ByHandle:
    info = _ByHandle()
    if not _KERNEL.GetFileInformationByHandle(handle, ctypes.byref(info)):
        _raise_winerror()
    if (
        _KERNEL.GetFileType(handle) != _DISK
        or info.attributes & _REPARSE
        or bool(info.attributes & _DIRECTORY) != directory
        or (not directory and info.links != 1)
    ):
        raise DraftError("wiki.write_path_unverified", path)
    # Reject DOS short-name and volume aliases rather than addressing a different
    # physical name (such as an alias for .draft-wiki) through a verified handle.
    name = ctypes.create_unicode_buffer(32768)
    count = _KERNEL.GetFinalPathNameByHandleW(handle, name, len(name), 0)
    if not count:
        _raise_winerror()
    expected = os.path.normcase("\\\\?\\" + str(path))
    if (
        count >= len(name)
        or os.path.normcase(name.value) != expected
        or (exact_leaf and Path(name.value).name != path.name)
    ):
        raise DraftError("wiki.write_path_unverified", path)
    return info


def _identity(info: _ByHandle) -> tuple[int, int, int]:
    return info.volume, info.index_high, info.index_low


def _signature(info: _ByHandle) -> tuple[int, ...]:
    return (
        *_identity(info),
        info.size_high,
        info.size_low,
        info.modified.dwHighDateTime,
        info.modified.dwLowDateTime,
        info.attributes,
        info.links,
    )


def _volume(anchor: str, path: Path) -> None:
    if not re.fullmatch(r"[A-Za-z]:\\", anchor) or _KERNEL.GetDriveTypeW(anchor) != _FIXED_DRIVE:
        raise DraftError("wiki.move_filesystem_unsupported", path)
    filesystem = ctypes.create_unicode_buffer(16)
    if not _KERNEL.GetVolumeInformationW(anchor, None, 0, None, None, None, filesystem, 16):
        _raise_winerror()
    if filesystem.value != "NTFS":
        raise DraftError("wiki.move_filesystem_unsupported", path)


def _pin_chain(stack: ExitStack, parent: Path) -> None:
    _volume(parent.anchor, parent)
    current = Path(parent.anchor)
    for index, part in enumerate(("", *parent.parts[1:])):
        if index:
            _checked_name(part, parent)
            current /= part
        # Hold every ancestor, not only the leaf of an absolute path. Do not share delete.
        handle = stack.enter_context(_open(current, _READ_ATTRIBUTES, _SHARE_READ))
        _info(handle, current, directory=True)


def _fence_moves(workspace: Path) -> None:
    for name in ("accepted.json", "completed.json"):
        entry = workspace / name
        try:
            entry.lstat()
        except FileNotFoundError as error:
            if error.winerror == _FILE_NOT_FOUND:
                continue
            raise
        # Even a corrupt or dangling receipt requires an explicit Linux recovery.
        raise DraftError("wiki.move_recovery_required", workspace)


def _security(handle: int) -> bytes:
    size = win.DWORD()
    success = _ADVAPI.GetKernelObjectSecurity(handle, _SECURITY_INFO, None, 0, ctypes.byref(size))
    if not success and ctypes.get_last_error() != _INSUFFICIENT_BUFFER:
        _raise_winerror()
    if not 0 < size.value <= 65536 * 3:
        raise OSError("Invalid NTFS security descriptor size")
    data = ctypes.create_string_buffer(size.value)
    if not _ADVAPI.GetKernelObjectSecurity(
        handle, _SECURITY_INFO, data, size.value, ctypes.byref(size)
    ):
        _raise_winerror()
    return data.raw[: size.value]


def _require_plain_metadata(path: Path, info: _ByHandle) -> None:
    # No EFS, compression, readonly, offline, or any metadata beyond a plain file.
    if info.attributes & ~(_ARCHIVE | _NORMAL):
        raise DraftError("wiki.write_path_unverified", path)
    entry = _StreamInfo()
    stream = _KERNEL.FindFirstStreamW(str(path), 0, ctypes.byref(entry), 0)
    if stream in (None, _INVALID_HANDLE):
        _raise_winerror()
    try:
        if entry.name != "::$DATA" or _KERNEL.FindNextStreamW(stream, ctypes.byref(entry)):
            raise DraftError("wiki.write_path_unverified", path)
        if ctypes.get_last_error() != _HANDLE_EOF:
            _raise_winerror()
    finally:
        _KERNEL.FindClose(stream)


def _read(handle: int, *, retain: bool) -> tuple[str, bytes]:
    digest = hashlib.sha256()
    chunks: list[bytes] = []
    buffer = ctypes.create_string_buffer(65536)
    count = win.DWORD()
    while True:
        if not _KERNEL.ReadFile(handle, buffer, len(buffer), ctypes.byref(count), None):
            _raise_winerror()
        if not count.value:
            return digest.hexdigest(), b"".join(chunks)
        chunk = buffer.raw[: count.value]
        digest.update(chunk)
        if retain:
            chunks.append(chunk)


def _observe(path: Path, *, retain: bool = False) -> tuple[_Observation, bytes]:
    try:
        with _open(path, _GENERIC_READ | _READ_CONTROL, _SHARE_READ | _SHARE_DELETE) as handle:
            before = _info(handle, path, exact_leaf=True)
            _require_plain_metadata(path, before)
            security = _security(handle)
            digest, data = _read(handle, retain=retain)
            after = _info(handle, path)
            with _open(path, _READ_ATTRIBUTES, _SHARE_READ | _SHARE_DELETE) as named_handle:
                named = _info(named_handle, path)
            if _signature(before) != _signature(after) or _signature(named) != _signature(after):
                raise DraftError("wiki.write_path_unverified", path)
            return _Observation(_identity(after), digest, security), data
    except FileNotFoundError as error:
        raise DraftError("wiki.write_page_missing", path) from error


def _write_data(handle: int, data: bytes) -> None:
    count = win.DWORD()
    for start in range(0, len(data), 65536):
        chunk = data[start : start + 65536]
        if not _KERNEL.WriteFile(handle, chunk, len(chunk), ctypes.byref(count), None):
            _raise_winerror()
        if count.value != len(chunk):
            raise OSError("Short NTFS stage write")
    if not _KERNEL.FlushFileBuffers(handle):
        _raise_winerror()


def _publish(page: Path, data: bytes, before: _Observation | None) -> None:
    stage = page.parent / f".draft-write-{uuid.uuid4().hex}.pending"
    # Enter before the cleanup block: never remove an entry that pre-existed CREATE_NEW.
    owned = False
    created: tuple[int, int, int] | None = None
    try:
        with _open(
            stage,
            _GENERIC_WRITE | _READ_CONTROL,
            _SHARE_READ | _SHARE_DELETE,
            _CREATE_NEW,
            _OPEN_REPARSE | _NORMAL,
        ) as handle:
            owned = True
            created = _identity(_info(handle, stage))
            if before is not None and _security(handle) != before.security:
                # Reject customized/incompatible metadata BEFORE writing any sensitive data.
                raise DraftError("wiki.write_path_unverified", page)
            _write_data(handle, data)
            with _open(stage, _READ_ATTRIBUTES, _SHARE_READ | _SHARE_DELETE) as named_handle:
                if _identity(_info(named_handle, stage)) != created:
                    raise DraftError("wiki.write_path_unverified", stage)
            if before is None:
                try:
                    os.rename(stage, page)  # Windows rename never clobbers an existing name.
                except FileExistsError as error:
                    raise DraftError("wiki.write_page_exists", page) from error
            else:
                current, _ = _observe(page)
                if current != before:
                    raise DraftError("wiki.write_digest_mismatch", page)
                os.replace(stage, page)  # Sibling on the same local NTFS volume.
        owned = False
    finally:
        if owned and created is not None:
            with (
                suppress(FileNotFoundError),
                _open(stage, _READ_ATTRIBUTES, _SHARE_READ | _SHARE_DELETE) as handle,
            ):
                if _identity(_info(handle, stage)) == created:
                    stage.unlink()


def write_windows_page(
    root: Path, page: Path, data: bytes, expected_sha256: str | None, *, append: bool
) -> str:
    """Write a plain page without changing ACLs or following reparse points."""
    if not root.is_absolute() or not page.is_absolute() or not page.is_relative_to(root):
        raise DraftError("wiki.write_path_unverified", page)
    _checked_name(page.name, page)
    workspace = root / ".draft-wiki"
    try:
        with ExitStack() as stack:
            _pin_chain(stack, page.parent)
            with suppress(FileExistsError):
                workspace.mkdir()
            folder = stack.enter_context(_open(workspace, _READ_ATTRIBUTES, _SHARE_READ))
            _info(folder, workspace, directory=True)
            lock = workspace / "lock"
            try:
                handle = stack.enter_context(
                    _open(lock, _GENERIC_READ | _GENERIC_WRITE, 0, _OPEN_ALWAYS)
                )
            except OSError as error:
                if error.winerror == _SHARING_VIOLATION:
                    raise DraftError("wiki.move_lock_busy", lock) from error
                raise
            _info(handle, lock)
            _fence_moves(workspace)

            before = None
            if expected_sha256 is not None:
                before, original = _observe(page, retain=append)
                if before.sha256 != expected_sha256:
                    raise DraftError("wiki.write_digest_mismatch", page)
                if append:
                    try:
                        original.decode("utf-8", errors="strict")
                    except UnicodeDecodeError as error:
                        raise DraftError("wiki.write_invalid_utf8", page) from error
                    data = original + data
            _publish(page, data, before)
    except OSError as error:
        raise DraftError("wiki.write_filesystem_error", page, details=(str(error),)) from error
    return hashlib.sha256(data).hexdigest()
