"""实验插件命令接头；普通根的产品范围在独立评审后确定。"""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections.abc import Mapping
from dataclasses import asdict
from pathlib import Path
from typing import cast

from draft.confirmed_changes import ConfirmedWrite, changes_for_write
from draft.errors import DraftError
from draft.paths import FilesystemProbe, select_managed_root
from draft.plugin_host import registry
from draft.plugin_host.contracts import InvocationOutcome, InvocationRequest, RunStatus
from draft.plugin_host.package import parse_arguments


def add_commands(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],  # pyright: ignore[reportPrivateUsage]
    shared: argparse.ArgumentParser,
) -> None:
    for name in (
        "install",
        "commands",
        "enable",
        "disable",
        "grant",
        "revoke",
        "uninstall",
        "invoke",
        "receipt",
    ):
        parser = subparsers.add_parser(name, parents=[shared], help=f"实验插件入口：{name}")
        parser.add_argument("--root", help="隔离的已登记 Wiki")
        parser.add_argument("--experimental", action="store_true", help="选择尚未冻结的插件接口")
        if name == "install":
            parser.add_argument("package", type=Path)
            parser.add_argument("--publisher-key", type=Path, required=True)
        elif name == "receipt":
            parser.add_argument("invocation_id")
        elif name != "commands":
            parser.add_argument("plugin_id")
        if name == "grant":
            parser.add_argument("--read", action="append", default=[])
            parser.add_argument("--publish", action="append", default=[])
            parser.add_argument("--settings", help="授权读取该插件的 Wiki 内相对 JSON 设置文件")
        if name == "invoke":
            parser.add_argument("entry")
            parser.add_argument("--arguments", required=True)
            parser.add_argument("--invocation-id", required=True)


def run(
    args: argparse.Namespace, cwd: Path, environ: Mapping[str, str]
) -> tuple[dict[str, object], int]:
    if not args.experimental:
        raise DraftError("plugin.experimental_required")
    managed = select_managed_root(
        explicit=args.root,
        environment_value=environ.get("DRAFT_ROOT"),
        physical_cwd=cwd,
        probe=FilesystemProbe(),
    )
    root = managed.path
    registry.wiki_identity(root)
    action = cast(str, args.plugin_command)
    if action == "install":
        plugin_id = registry.install(root, cwd / args.package, cwd / args.publisher_key)
        return {"result_type": "plugin_install", "plugin_id": plugin_id}, 0
    if action == "commands":
        return {
            "result_type": "plugin_commands",
            "commands": [asdict(item) for item in registry.list_commands(root)],
        }, 0
    if action == "receipt":
        return asdict(registry.read_receipt(root, args.invocation_id)), 0
    if action == "invoke":
        from draft.plugin_host.service import invoke

        try:
            arguments = parse_arguments(json.loads(args.arguments))
        except (ValueError, RecursionError) as error:
            raise DraftError("plugin.arguments_invalid") from error
        outcome = invoke(
            root, InvocationRequest(args.plugin_id, args.entry, arguments, args.invocation_id)
        )
        return asdict(outcome), 0 if outcome.status is RunStatus.COMPLETED else 3
    registry.change_registration(
        root,
        args.plugin_id,
        action,
        tuple(getattr(args, "read", ())),
        tuple(getattr(args, "publish", ())),
        settings_file=getattr(args, "settings", None),
    )
    return {"result_type": "plugin_registration", "action": action, "plugin_id": args.plugin_id}, 0


def after_changes(
    root: Path, changes: tuple[ConfirmedWrite, ...], *, maintenance: bool = False
) -> list[dict[str, object]]:
    # Existing commands remain independent of plugin configuration failures.
    if not changes and not maintenance:
        return []
    outcomes: list[InvocationOutcome] = []
    try:
        if not (registry.state_directory() / "registry.sqlite3").exists():
            return []
        from draft.graph import read_marker
        from draft.models import RootState

        if read_marker(root).root_state is not RootState.REGISTERED:
            return []
        from draft.plugin_host.service import dispatch_maintenance, dispatch_notices

        for write in changes:
            outcomes.extend(
                dispatch_notices(root, tuple(asdict(change) for change in changes_for_write(write)))
            )
        if maintenance:
            outcomes.extend(
                dispatch_maintenance(
                    root, attempted=frozenset(outcome.plugin_id for outcome in outcomes)
                )
            )
        return [asdict(outcome) for outcome in outcomes]
    except (DraftError, OSError, sqlite3.Error, UnicodeError) as error:
        return [
            *(asdict(outcome) for outcome in outcomes),
            {
                "status": RunStatus.FAILED,
                "error": error.code if isinstance(error, DraftError) else "plugin.host_io_failed",
            },
        ]
