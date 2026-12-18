"""串行化同一个 Wiki 内同一个插件的调用与恢复。"""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Generator
from contextlib import contextmanager

from draft.errors import DraftError
from draft.plugin_host import registry


@contextmanager
def claim_plugin(wiki_identity: str, plugin: str) -> Generator[bool, None, None]:
    if os.name != "posix":
        raise DraftError("plugin.platform_unverified")
    import fcntl

    directory = registry.state_directory() / "running"
    key = hashlib.sha256(f"{wiki_identity}\0{plugin}".encode()).hexdigest()
    path = directory / key
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise DraftError("plugin.state_invalid")
    directory.mkdir(exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise DraftError("plugin.state_invalid")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True
    finally:
        os.close(fd)
