"""实验宿主的调用、授权和单项效果类型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from draft.plugin_host.manifest import CommandDeclaration, PluginManifest

MAX_MODULE = 4 * 1024 * 1024
MAX_BYTES = 1024 * 1024
MAX_PAGES = 10000
FUEL = 10_000_000
MEMORY_BYTES = 16 * 1024 * 1024
TIMEOUT_SECONDS = 5.0


class PluginABI(StrEnum):
    FORMAL = "draft_1"
    EXPERIMENTAL = "draft_experimental_1"


class GrantCleanup(StrEnum):
    PENDING = "pending"
    COMPLETE = "complete"
    SUPERSEDED = "superseded"


class CacheCleanup(StrEnum):
    DEFERRED = "deferred"
    COMPLETE = "complete"
    PRESERVED_UNVERIFIED = "preserved_unverified"
    SUPERSEDED = "superseded"


class Capability(StrEnum):
    READ = "pages.read"
    PUBLISH = "derived.publish"
    WRITE_METADATA = "pages.metadata.write"
    SETTINGS = "settings.read"
    HANDOFF = "trash.handoff"


class SettingKind(StrEnum):
    WIKI_PATH = "wiki-path"
    PAGE_PATH = "page-path"


class CapabilityAccess(StrEnum):
    USE = "use"
    PROVIDE = "provide"


class ResolutionStatus(StrEnum):
    AVAILABLE = "available"
    ABSENT = "absent"
    AMBIGUOUS = "ambiguous"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, order=True)
class CapabilityInterface:
    name: str
    major: int


@dataclass(frozen=True)
class ProvidedCapability:
    interface: CapabilityInterface
    command: str


@dataclass(frozen=True)
class CapabilityProvider:
    plugin_id: str
    package_digest: str
    plugin_version: str
    command: str
    reads: tuple[str, ...]


@dataclass(frozen=True)
class CapabilityResolution:
    interface: CapabilityInterface
    scope: str
    status: ResolutionStatus
    providers: tuple[CapabilityProvider, ...] = ()
    selected: CapabilityProvider | None = None


class RunStatus(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"
    UNCONFIRMED = "unconfirmed"
    BUSY = "busy"


class EffectStatus(StrEnum):
    PUBLISHED = "published"
    UPDATED = "updated"
    UNCHANGED = "unchanged"
    REJECTED = "rejected"
    NOT_WRITTEN = "not_written"
    ROLLED_BACK = "rolled_back"
    UNCONFIRMED = "unconfirmed"


@dataclass(frozen=True)
class RuntimeDeclaration:
    capabilities: tuple[Capability, ...]
    subscriptions: tuple[str, ...]
    notification_command: str | None
    notification_arguments: dict[str, str]
    wiki_settings: dict[str, SettingKind] = field(default_factory=dict[str, SettingKind])
    uses: tuple[CapabilityInterface, ...] = ()
    provides: tuple[ProvidedCapability, ...] = ()
    publishes_notices: tuple[CapabilityInterface, ...] = ()
    maintenance: bool = False
    abi: PluginABI = PluginABI.EXPERIMENTAL


@dataclass(frozen=True)
class InstalledPlugin:
    plugin_id: str
    digest: str
    manifest: PluginManifest
    runtime: RuntimeDeclaration
    module: bytes
    enabled: bool
    reads: tuple[str, ...]
    publishes: tuple[str, ...]
    settings_file: str | None = None
    uses: tuple[CapabilityInterface, ...] = ()
    provides: tuple[CapabilityInterface, ...] = ()
    metadata_writes: tuple[str, ...] = ()
    handoffs: tuple[str, ...] = ()


@dataclass(frozen=True)
class CommandInfo:
    plugin_id: str
    enabled: bool
    command: CommandDeclaration
    wiki_settings: dict[str, SettingKind] = field(default_factory=dict[str, SettingKind])


@dataclass(frozen=True)
class PublicationConsent:
    target: str
    expected_sha256: str


@dataclass(frozen=True)
class InvocationRequest:
    plugin_id: str
    command: str
    arguments: dict[str, str]
    invocation_id: str
    notices: tuple[dict[str, str], ...] = ()
    takeover: PublicationConsent | None = None


@dataclass(frozen=True)
class EffectOutcome:
    path: str
    operation_id: str
    status: EffectStatus
    error: str | None = None


@dataclass(frozen=True)
class MetadataEffectOutcome:
    targets: tuple[str, ...]
    operation_id: str
    status: EffectStatus
    error: str | None = None


@dataclass(frozen=True)
class HandoffEffectOutcome:
    trash_id: str
    attempt: str
    status: str
    kind: str = "trash_handoff"


@dataclass(frozen=True)
class InvocationOutcome:
    plugin_id: str
    invocation_id: str
    status: RunStatus
    effects: tuple[EffectOutcome | MetadataEffectOutcome | HandoffEffectOutcome, ...] = ()
    error: str | None = None
    notices: tuple[dict[str, str], ...] = field(default_factory=tuple)
    details: tuple[str, ...] = ()
