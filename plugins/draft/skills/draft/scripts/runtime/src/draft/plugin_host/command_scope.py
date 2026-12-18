"""一次命令的插件登记与授权快照。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from draft.plugin_host import batch_config, registry
from draft.plugin_host.contracts import Capability, InstalledPlugin


@dataclass(frozen=True)
class CommandSnapshot:
    plugins: tuple[InstalledPlugin, ...]
    metadata_page_limit: int

    @property
    def has_enabled_plugins(self) -> bool:
        return any(plugin.enabled for plugin in self.plugins)

    @property
    def delegates_automatic_handoff(self) -> bool:
        return any(
            plugin.enabled
            and plugin.runtime.maintenance
            and Capability.HANDOFF in plugin.runtime.capabilities
            and plugin.reads
            and plugin.handoffs
            for plugin in self.plugins
        )


def capture_command_snapshot(wiki: Path) -> CommandSnapshot:
    plugins = registry.installed_plugins(wiki)
    page_limit = batch_config.DEFAULT_PAGES
    if any(Capability.WRITE_METADATA in plugin.runtime.capabilities for plugin in plugins):
        page_limit = batch_config.read_limit(
            registry.state_directory(), registry.wiki_identity(wiki)
        )
    return CommandSnapshot(plugins, page_limit)
