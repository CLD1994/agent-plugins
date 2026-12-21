"""插件宿主只接收已登记且启用 YAML 页头的 Wiki。"""

from draft.graph import MarkerState, WikiPageProtocol
from draft.models import RootState


def plugin_root_rejection(marker: MarkerState) -> str | None:
    if marker.root_state is not RootState.REGISTERED:
        return "plugin.root_scope_unverified"
    if marker.page_protocol is not WikiPageProtocol.YAML or not marker.yaml_cli_enabled:
        return "plugin.page_protocol_unsupported"
    return None
