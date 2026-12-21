"""Draft 插件的命令行入口与兼容查证。"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import time
from collections.abc import Mapping
from dataclasses import asdict
from pathlib import Path
from typing import cast

from draft.confirmed_changes import ConfirmedWrite, changes_for_write, collect_confirmed_changes
from draft.errors import DraftError
from draft.graph import WikiPageProtocol
from draft.paths import FilesystemProbe, select_managed_root
from draft.plugin_admission import plugin_root_rejection
from draft.plugin_host import registry
from draft.plugin_host.capability_declarations import parse_interface_argument
from draft.plugin_host.command_scope import CommandSnapshot, capture_command_snapshot
from draft.plugin_host.contracts import (
    TIMEOUT_SECONDS,
    InvocationOutcome,
    InvocationRequest,
    PluginABI,
    PublicationConsent,
    RunStatus,
)
from draft.plugin_host.package import parse_arguments


def add_commands(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],  # pyright: ignore[reportPrivateUsage]
    shared: argparse.ArgumentParser,
) -> None:
    commands = {
        "install": "安装并核验签名插件包",
        "install-receipt": "只读查证安装请求",
        "commands": "列出已登记插件的命令和参数",
        "enable": "启用当前 Wiki 的插件",
        "disable": "停用插件，保留授权",
        "grant": "设置当前 Wiki 的插件授权",
        "revoke": "撤销当前 Wiki 的插件授权",
        "uninstall": "移除插件登记并清理本机授权与可重建缓存",
        "uninstall-receipt": "只读查证卸载请求",
        "recover-uninstall": "继续清理已卸载插件的本机文件",
        "invoke": "运行指定插件命令",
        "receipt": "只读查证插件调用",
        "metadata-receipt": "只读查证一次批量页头写入",
        "recover-publication": "恢复一次派生页发布",
        "recover-metadata": "恢复一次批量页头写入",
        "metadata-limit": "查看或设置 Wiki 的单批页数上限",
        "capabilities": "查找可用的插件能力",
        "select-capability": "选择或清除插件能力提供方",
        "handoff-receipt": "只读查证插件交接",
        "recover-handoff": "继续收尾已接收的回收交接",
    }
    for name, help_text in commands.items():
        parser = subparsers.add_parser(name, parents=[shared], help=help_text)
        parser.add_argument("--root", help="Wiki 根目录；正式插件只支持已登记的 YAML Wiki")
        if name != "metadata-receipt":
            parser.add_argument("--experimental", action="store_true", help="使用实验兼容入口")
        if name == "install":
            parser.add_argument("package", type=Path)
            parser.add_argument("--publisher-key", type=Path, required=True)
            parser.add_argument("--upgrade", action="store_true")
            parser.add_argument("--install-id")
            parser.add_argument("--expect-installed", help="升级时须提供已安装包的 SHA-256 摘要")
        elif name == "uninstall":
            parser.add_argument("plugin_id")
            parser.add_argument("--uninstall-id")
        elif name in ("uninstall-receipt", "recover-uninstall"):
            parser.add_argument("uninstall_id")
        elif name == "install-receipt":
            parser.add_argument("install_id")
        elif name in ("receipt", "metadata-receipt", "recover-publication", "recover-metadata"):
            parser.add_argument("invocation_id")
            if name != "receipt":
                parser.add_argument("operation_id")
        elif name == "metadata-limit":
            parser.add_argument("--pages", type=int, help="维护者设置的单批最大页数")
        elif name in ("handoff-receipt", "recover-handoff"):
            parser.add_argument("trash_id", help="回收条目 ID")
            if name == "handoff-receipt":
                choice = parser.add_mutually_exclusive_group()
                choice.add_argument(
                    "--expect", help="操作前保存的 lookup JSON，用于核对条目与 Wiki"
                )
                choice.add_argument("--attempt")
            else:
                parser.add_argument("--attempt")
        elif name != "commands":
            parser.add_argument("plugin_id")
        if name == "grant":
            parser.add_argument("--read", action="append", default=[])
            parser.add_argument("--publish", action="append", default=[])
            parser.add_argument(
                "--write-metadata",
                action="append",
                default=[],
                help="授权修改指定页面内的插件自有字段",
            )
            parser.add_argument("--settings", help="授权读取该插件的 Wiki 内相对 JSON 设置文件")
            parser.add_argument("--handoff", action="append", default=[])
            parser.add_argument(
                "--use", action="append", default=[], help="授权使用能力 NAME@MAJOR"
            )
            parser.add_argument(
                "--provide", action="append", default=[], help="授权提供能力 NAME@MAJOR"
            )
        if name in ("capabilities", "select-capability"):
            parser.add_argument("interface", help="能力名与主版本 NAME@MAJOR")
            parser.add_argument("--scope", required=True, help="请求的 Wiki 相对页面范围")
        if name == "select-capability":
            selection = parser.add_mutually_exclusive_group(required=True)
            selection.add_argument("--provider", help="已获准提供方的完整身份")
            selection.add_argument("--clear", action="store_true", help="清除本机选择")
        if name in ("invoke", "read-derived"):
            parser.add_argument("entry")
            if name == "read-derived":
                parser.add_argument("page")
            else:
                parser.add_argument("--take-over")
                parser.add_argument("--expect-sha256")
            parser.add_argument("--arguments", required=True)
            parser.add_argument("--invocation-id", required=True)


def _inspect_builtin_trash_receipt(
    root: Path, trash_id: str, expected_json: str | None
) -> dict[str, object]:
    from draft.plugin_host.handoff_receipts import inspect_builtin_handoff, parse_handoff_lookup

    expected = None if expected_json is None else parse_handoff_lookup(expected_json)
    return {
        "result_type": "plugin_handoff_receipt",
        **asdict(inspect_builtin_handoff(root, trash_id, expected)),
    }


_FORMAL_SWITCHABLE_OUTPUT = frozenset(
    {
        "install-receipt",
        "uninstall-receipt",
        "handoff-receipt",
        "receipt",
        "recover-metadata",
        "recover-publication",
        "recover-uninstall",
        "recover-handoff",
    }
)


def uses_compact_plugin_output(args: argparse.Namespace) -> bool:
    action = args.plugin_command
    return action == "metadata-receipt" or (
        not args.experimental and action in _FORMAL_SWITCHABLE_OUTPUT
    )


def run(
    args: argparse.Namespace, cwd: Path, environ: Mapping[str, str]
) -> tuple[dict[str, object], int]:
    action = cast(str, args.plugin_command)
    compact = uses_compact_plugin_output(args)
    managed = select_managed_root(
        explicit=args.root,
        environment_value=environ.get("DRAFT_ROOT"),
        physical_cwd=cwd,
        probe=FilesystemProbe(),
    )
    root = managed.path
    rejection = plugin_root_rejection(managed.marker)
    if rejection is not None:
        if (
            rejection == "plugin.page_protocol_unsupported"
            and managed.marker.page_protocol is WikiPageProtocol.BLOCKQUOTE
            and action == "handoff-receipt"
            and args.attempt is None
            and args.experimental
        ):
            return _inspect_builtin_trash_receipt(root, args.trash_id, args.expect), 0
        raise DraftError(rejection, root)
    if compact and action in ("metadata-receipt", "recover-metadata"):
        from draft.plugin_host.metadata_receipts import (
            read_metadata_receipt,
            recover_metadata_batch,
        )

        command = read_metadata_receipt if action == "metadata-receipt" else recover_metadata_batch
        return command(root, args.invocation_id, args.operation_id), 0
    identity = registry.wiki_identity(root)
    management_abi = None if args.experimental else PluginABI.FORMAL
    if action == "install":
        from draft.plugin_host.install_sources import DEFAULT_REGISTRY, RemoteSource
        from draft.plugin_host.installation import install

        package: Path | RemoteSource
        if args.git is not None:
            if args.ref is None or args.registry is not None:
                raise DraftError("plugin.source_invalid")
            package = RemoteSource.git(args.git, args.ref, args.subdir or "", cwd)
        elif args.npm is not None:
            if args.ref is not None or args.subdir is not None:
                raise DraftError("plugin.source_invalid")
            package = RemoteSource.npm(args.registry or DEFAULT_REGISTRY, args.npm)
        else:
            if any(value is not None for value in (args.ref, args.subdir, args.registry)):
                raise DraftError("plugin.source_invalid")
            package = cwd / args.package
        return install(
            root,
            package,
            cwd / args.publisher_key,
            upgrade=args.upgrade,
            request_id=args.install_id,
            expected=args.expect_installed,
            abi=PluginABI.EXPERIMENTAL if args.experimental else PluginABI.FORMAL,
        ), 0
    if action == "install-receipt":
        from draft.plugin_host.installation import inspect_install

        receipt = inspect_install(root, args.install_id)
        if not compact:
            return receipt, 0
        status = receipt["status"]
        if status == "not_recorded":
            raise DraftError("plugin.install_receipt_missing")
        if status not in ("installed", "unconfirmed"):
            raise DraftError("plugin.state_invalid")
        payload = {
            "install_id": args.install_id,
            "status": status,
            "source": receipt["source"],
        }
        if status == "installed":
            payload.update(plugin_id=receipt["plugin_id"], digest=receipt["digest"])
        return payload, 0
    if action == "commands":
        return {
            "result_type": "plugin_commands",
            "commands": [asdict(item) for item in registry.list_commands(root, abi=management_abi)],
        }, 0
    if action == "receipt":
        from draft.plugin_host.metadata_receipts import inspect_metadata_batches
        from draft.plugin_host.publication_receipts import inspect_publications

        receipt = registry.read_receipt(root, args.invocation_id)
        if compact:
            from draft.plugin_host.receipt_output import invocation_receipt_payload

            return invocation_receipt_payload(root, receipt), 0
        payload = asdict(receipt)
        evidence = inspect_publications(root, receipt)
        if evidence:
            payload["publication_evidence"] = evidence
        metadata_evidence = inspect_metadata_batches(root, receipt)
        if metadata_evidence:
            payload["metadata_evidence"] = metadata_evidence
        return payload, 0
    if action == "metadata-limit":
        from draft.plugin_host import batch_config

        directory = registry.state_directory()
        if args.pages is not None:
            batch_config.save_limit(directory, identity, args.pages)
        return {
            "result_type": "plugin_metadata_limit",
            "pages": batch_config.read_limit(directory, identity),
        }, 0
    if action == "recover-metadata":
        from draft.plugin_host.metadata_receipts import recover_metadata

        return asdict(recover_metadata(root, args.invocation_id, args.operation_id)), 0
    if action == "recover-publication":
        from draft.plugin_host.publication_receipts import (
            publication_effect_for,
            recover_publication,
        )

        recovered = recover_publication(root, args.invocation_id, args.operation_id)
        if compact:
            from draft.plugin_host.receipt_output import publication_payload

            return publication_payload(publication_effect_for(recovered, args.operation_id)), 0
        return asdict(recovered), 0
    if action in ("handoff-receipt", "recover-handoff"):
        from draft.plugin_host.handoff import inspect_handoff, recover_handoff

        if compact:
            if action == "handoff-receipt" and args.expect is not None:
                raise DraftError("plugin.handoff_lookup_invalid")
            handoff_command = inspect_handoff if action == "handoff-receipt" else recover_handoff
            handoff = handoff_command(root, args.trash_id, args.attempt)
            return {
                "trash_id": handoff.trash_id,
                "attempt": handoff.attempt,
                "status": handoff.status,
            }, 0
        if action == "recover-handoff":
            return {
                "result_type": "plugin_handoff_receipt",
                **asdict(recover_handoff(root, args.trash_id, args.attempt)),
            }, 0
        if args.expect is None:
            try:
                receipt = inspect_handoff(root, args.trash_id, args.attempt)
                return {"result_type": "plugin_handoff_receipt", **asdict(receipt)}, 0
            except DraftError as error:
                if args.attempt is not None or error.code != "plugin.handoff_receipt_missing":
                    raise
        return _inspect_builtin_trash_receipt(root, args.trash_id, args.expect), 0
    if action in ("capabilities", "select-capability"):
        from draft.plugin_host.capabilities import discover_capability, select_capability

        interface = parse_interface_argument(args.interface)
        if action == "select-capability":
            select_capability(
                root, args.plugin_id, interface, args.scope, args.provider, abi=management_abi
            )
            return {"result_type": "plugin_capability_selection", "interface": asdict(interface)}, 0
        resolution = discover_capability(
            root, args.plugin_id, interface, args.scope, abi=management_abi
        )
        # 本次转交的读取约束用于宿主内部核验，不改变静态发现响应。
        payload = asdict(
            resolution,
            dict_factory=lambda fields: dict(
                (key, value) for key, value in fields if key != "reads"
            ),
        )
        return {"result_type": "plugin_capabilities", **payload}, 0
    if action == "read-derived":
        return read_derived(args, root), 0
    if action == "invoke":
        from draft.graph import read_marker
        from draft.plugin_host.service import invoke

        try:
            arguments = parse_arguments(json.loads(args.arguments))
        except (ValueError, RecursionError) as error:
            raise DraftError("plugin.arguments_invalid") from error
        takeover = None
        if args.take_over is not None or args.expect_sha256 is not None:
            from draft.plugin_host.paths import checked_path

            if (
                args.take_over is None
                or args.expect_sha256 is None
                or not re.fullmatch("[0-9a-f]{64}", args.expect_sha256)
            ):
                raise DraftError("plugin.takeover_invalid")
            target = checked_path(root, args.take_over)
            if target.suffix != ".md":
                raise DraftError("plugin.takeover_invalid")
            takeover = PublicationConsent(target.as_posix(), args.expect_sha256)
        request = InvocationRequest(
            args.plugin_id, args.entry, arguments, args.invocation_id, takeover=takeover
        )
        snapshot = capture_command_snapshot(
            root,
            abi=PluginABI.EXPERIMENTAL if args.experimental else PluginABI.FORMAL,
            selector=request.plugin_id,
        )
        deadline = time.monotonic() + TIMEOUT_SECONDS
        yaml_wiki = read_marker(root).page_protocol is WikiPageProtocol.YAML
        with collect_confirmed_changes(
            persist_for_maintenance=yaml_wiki and snapshot.has_enabled_plugins
        ) as confirmed:
            outcome = invoke(root, request, snapshot=snapshot, deadline=deadline)
        # 即使插件在写入后报错，已确认的核心写入仍应通知。不可把调用失败混同写入失败。
        payload = asdict(outcome)
        if yaml_wiki and confirmed:
            runs = after_changes(
                root, tuple(confirmed), snapshot=snapshot, deadline=deadline, maintenance=True
            )
            if runs:
                payload["plugin_runs"] = runs
        return payload, 0 if outcome.status is RunStatus.COMPLETED else 3
    if action in ("uninstall", "uninstall-receipt", "recover-uninstall"):
        from draft.plugin_host import uninstallation

        if action == "uninstall":
            receipt = uninstallation.commit_uninstall(
                root, args.plugin_id, args.uninstall_id, identity, abi=management_abi
            )
            receipt = uninstallation.recover_uninstall(root, receipt.uninstall_id, identity)
        elif action == "uninstall-receipt":
            receipt = uninstallation.read_uninstall_receipt(root, args.uninstall_id)
        else:
            receipt = uninstallation.recover_uninstall(root, args.uninstall_id, identity)
        if compact or (action == "uninstall" and management_abi is not None):
            return {
                "uninstall_id": receipt.uninstall_id,
                "plugin_id": receipt.plugin_id,
                "status": "removed",
                "grant_cleanup": receipt.grant_cleanup,
                "cache_cleanup": receipt.cache_cleanup,
            }, 0
        return {
            "result_type": "plugin_registration"
            if action == "uninstall"
            else "plugin_uninstall_receipt",
            "action": "uninstall",
            **asdict(receipt),
        }, 0
    plugin_id = registry.change_registration(
        root,
        args.plugin_id,
        action,
        tuple(getattr(args, "read", ())),
        tuple(getattr(args, "publish", ())),
        metadata_writes=tuple(getattr(args, "write_metadata", ())),
        handoffs=tuple(getattr(args, "handoff", ())),
        settings_file=getattr(args, "settings", None),
        uses=tuple(parse_interface_argument(item) for item in getattr(args, "use", ())),
        provides=tuple(parse_interface_argument(item) for item in getattr(args, "provide", ())),
        abi=management_abi,
    )
    registration: dict[str, object] = {
        "result_type": "plugin_registration",
        "action": action,
        "plugin_id": plugin_id if management_abi is not None else args.plugin_id,
    }
    return registration, 0


def read_derived(args: argparse.Namespace, root: Path) -> dict[str, object]:
    """只返回有当前来源证据的派生正文，且不沿用未确认的刷新。"""
    from draft.plugin_host.contracts import EffectOutcome, EffectStatus
    from draft.plugin_host.current_publication import read_current_publication
    from draft.plugin_host.package import validate_arguments
    from draft.plugin_host.paths import checked_path
    from draft.plugin_host.service import invoke

    snapshot = capture_command_snapshot(root)
    plugin = registry.select_plugin(root, args.plugin_id, installed=snapshot.plugins)
    registry.require_authorized(plugin)
    target = checked_path(root, args.page)
    if target.suffix != ".md" or target.as_posix() not in plugin.publishes:
        raise DraftError("plugin.permission_denied")
    try:
        arguments = parse_arguments(json.loads(args.arguments))
    except (ValueError, RecursionError) as error:
        raise DraftError("plugin.arguments_invalid") from error
    validate_arguments(plugin.manifest, args.entry, arguments)
    if re.fullmatch("[0-9a-f]{32}", args.invocation_id) is None:
        raise DraftError("plugin.invocation_invalid")
    request = InvocationRequest(plugin.plugin_id, args.entry, arguments, args.invocation_id)
    deadline = time.monotonic() + TIMEOUT_SECONDS
    found = read_current_publication(root, target, snapshot, request)
    refreshed = found is None
    if found is None:
        outcome = invoke(
            root, request, snapshot=snapshot, deadline=deadline, force_publication=True
        )
        if outcome.status is not RunStatus.COMPLETED:
            raise DraftError(
                outcome.error or "plugin.derived_unconfirmed",
                target,
                details=(outcome.invocation_id,),
            )
        effects = tuple(
            effect
            for effect in outcome.effects
            if isinstance(effect, EffectOutcome)
            and effect.path == target.as_posix()
            and effect.status is EffectStatus.PUBLISHED
        )
        found = read_current_publication(root, target, snapshot, request)
        if found is None or not any(effect.operation_id == found[0] for effect in effects):
            raise DraftError("plugin.derived_unconfirmed", target, details=(outcome.invocation_id,))
    operation, body = found
    return {
        "result_type": "plugin_derived_current",
        "path": target.as_posix(),
        "operation_id": operation,
        "refreshed": refreshed,
        "content": body,
    }


def capture_maintenance_snapshot(root: Path) -> tuple[CommandSnapshot | None, str | None]:
    """插件配置不可读时，核心照常保存并保留补办依据。"""
    try:
        return capture_command_snapshot(root, abi=PluginABI.FORMAL), None
    except (DraftError, OSError, sqlite3.Error, UnicodeError) as error:
        return None, error.code if isinstance(error, DraftError) else "plugin.host_io_failed"


def after_changes(
    root: Path,
    changes: tuple[ConfirmedWrite, ...],
    *,
    snapshot: CommandSnapshot | None,
    snapshot_error: str | None = None,
    deadline: float | None = None,
    maintenance: bool = False,
) -> list[dict[str, object]]:
    # Existing commands remain independent of plugin configuration failures.
    if not changes and not maintenance:
        return []
    if snapshot_error is not None:
        return [{"status": RunStatus.FAILED, "error": snapshot_error}]
    if snapshot is None or not snapshot.has_enabled_plugins:
        return []
    outcomes: list[InvocationOutcome] = []
    try:
        from draft.graph import read_marker
        from draft.plugin_host.service import (
            dispatch_maintenance,
            dispatch_notices,
            reconcile_confirmed_writes,
        )

        marker = read_marker(root)
        if plugin_root_rejection(marker) is not None:
            return []
        end = time.monotonic() + TIMEOUT_SECONDS if deadline is None else deadline
        with collect_confirmed_changes(persist_for_maintenance=True, marker=marker) as followups:

            def deliver(write: ConfirmedWrite) -> None:
                outcomes.extend(
                    dispatch_notices(
                        root,
                        tuple(asdict(change) for change in changes_for_write(write)),
                        snapshot=snapshot,
                        deadline=end,
                        origin_plugin=write.origin_plugin,
                    )
                )

            def deliver_followups(start: int) -> int:
                while start < len(followups) and time.monotonic() < end:
                    deliver(followups[start])
                    start += 1
                return start

            for write in changes:
                deliver(write)
            delivered = deliver_followups(0)
            if maintenance and delivered == len(followups):
                reconcile_confirmed_writes(root, snapshot=snapshot, deadline=end)
                outcomes.extend(
                    dispatch_maintenance(
                        root,
                        snapshot=snapshot,
                        deadline=end,
                        attempted=frozenset(outcome.plugin_id for outcome in outcomes),
                    )
                )
                deliver_followups(delivered)
        # 未投递的后续写入已有核心记录，下一次合格命令按现状补办。
        return [asdict(outcome) for outcome in outcomes]
    except (DraftError, OSError, sqlite3.Error, UnicodeError) as error:
        return [
            *(asdict(outcome) for outcome in outcomes),
            {
                "status": RunStatus.FAILED,
                "error": error.code if isinstance(error, DraftError) else "plugin.host_io_failed",
            },
        ]
