"""从已登记的根目录和页头协议计算本机的 Wiki 身份。"""

import hashlib
from pathlib import Path

from draft.errors import DraftError
from draft.graph import MarkerState, WikiPageProtocol, read_marker
from draft.models import RootState


def registered_wiki_identity(root: Path, marker: MarkerState) -> str:
    if marker.page_protocol is WikiPageProtocol.YAML and not marker.yaml_cli_enabled:
        raise DraftError("plugin.page_protocol_unsupported", root)
    if marker.root_state is not RootState.REGISTERED:
        raise DraftError("plugin.root_scope_unverified")
    info = root.stat()
    scope = f"{root}\0{info.st_dev}\0{info.st_ino}"
    if marker.page_protocol is WikiPageProtocol.YAML:
        scope += "\0yaml"
    return hashlib.sha256(scope.encode()).hexdigest()


def read_registered_wiki_identity(wiki: Path) -> str:
    root = wiki.resolve(strict=True)
    return registered_wiki_identity(root, read_marker(root))
