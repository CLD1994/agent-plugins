"""一次命令的插件登记与授权快照。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from draft.errors import DraftError
from draft.plugin_host import batch_config, registry
from draft.plugin_host.contracts import Capability, InstalledPlugin, PluginABI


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


def capture_command_snapshot(
    wiki: Path, *, abi: PluginABI = PluginABI.EXPERIMENTAL, selector: str | None = None
) -> CommandSnapshot:
    installed = registry.installed_plugins(wiki)
    plugins = tuple(plugin for plugin in installed if plugin.runtime.abi is abi)
    if selector is not None:
        try:
            registry.select_plugin(wiki, selector, installed=plugins)
        except DraftError as error:
            if error.code == "plugin.not_installed" and any(
                selector in (plugin.plugin_id, plugin.manifest.name) for plugin in installed
            ):
                raise DraftError("plugin.interface_incompatible") from error
            raise
    page_limit = batch_config.DEFAULT_PAGES
    if any(Capability.WRITE_METADATA in plugin.runtime.capabilities for plugin in plugins):
        page_limit = batch_config.read_limit(
            registry.state_directory(), registry.wiki_identity(wiki)
        )
    return CommandSnapshot(plugins, page_limit)
