from __future__ import annotations

import os
from contextlib import suppress
from pathlib import Path

from draft.checker import check_draft
from draft.diagnostic_codes import OPERATION_EXTERNAL_CHANGE, CheckCode, RootCode
from draft.errors import DraftError
from draft.graph import (
    INTERNAL_DIR,
    MARKER_PATH,
    ROOT_PAGE,
    WikiPageProtocol,
    marker_bytes,
)
from draft.models import (
    FileMutation,
    MutationKind,
    OperationKind,
    OperationPlan,
    OperationResult,
    RootState,
)
from draft.operations import (
    durable_write,
    fsync_directory,
)
from draft.paths import resolve_draft_root


def create_marker_parent_durably(root: Path) -> None:
    (root / INTERNAL_DIR).mkdir(exist_ok=True)
    fsync_directory(root)


def _index_template(title: str) -> str:
    return f"# {title}\n\n> 状态：`已关闭：纯导航页，不表达独立结论`\n\n## 子主题\n"


def initialize(
    root: Path,
    *,
    root_state: RootState = RootState.REGISTERED,
    protocol: WikiPageProtocol = WikiPageProtocol.BLOCKQUOTE,
    yaml_cli_enabled: bool = False,
) -> None:
    """创建全新受管根：``init ROOT`` 为 registered，``init --candidate ROOT`` 为 candidate。

    使用耐久发布 + 可证明回滚协议：任何失败都不留下看似成功的半初始化根。
    不再经由 candidate check + provisional marker 绕一圈创建正式根。
    """
    target = resolve_draft_root(root, allow_missing=True)
    pre_existing = target.exists()
    if pre_existing:
        if target.is_symlink() or not target.is_dir():
            raise DraftError(RootCode.INVALID.value, target)
        if any(target.iterdir()):
            raise DraftError("init.not_empty", target)
    marker_content = marker_bytes(
        root_state, protocol=protocol, yaml_cli_enabled=yaml_cli_enabled
    )
    if protocol is WikiPageProtocol.YAML:
        from draft.frontmatter import FrontmatterMetadata
        from draft.models import StatusValue
        from draft.vocabulary import StatusCode
        from draft.yaml_page_io import make_yaml_page

        metadata = FrontmatterMetadata(
            StatusValue(StatusCode.CLOSED, "纯导航页，不表达独立结论"), None, ()
        )
        index_text = make_yaml_page(ROOT_PAGE, metadata, target.name, "\n## 子主题\n")
    else:
        index_text = _index_template(target.name)
    created: list[Path] = []
    try:
        if not pre_existing:
            target.mkdir(parents=True)
            created.append(target)
        index = target / ROOT_PAGE
        index.write_text(index_text, encoding="utf-8")
        created.append(index)
        pages = target / "pages"
        pages.mkdir()
        created.append(pages)
        create_marker_parent_durably(target)
        created.append(target / INTERNAL_DIR)
        durable_write(target, MARKER_PATH, marker_content)
        # marker 也纳入通用清理集合：最终检查返回错误或抛异常等任何确定性失败都必须
        # 回滚 marker，不能把"有效 marker + 缺失骨架"伪装成已完成初始化（规格 §6）。
        # 进程级中断（BaseException）不进入 except，保留已完成的根。
        created.append(target / MARKER_PATH)
        if protocol is WikiPageProtocol.YAML:
            from draft.graph import read_marker_snapshot

            snapshot = read_marker_snapshot(target, allow_yaml=True)
            if snapshot.raw_bytes != marker_content:
                raise DraftError(OPERATION_EXTERNAL_CHANGE, target / MARKER_PATH)
            report = check_draft(target, marker_state=snapshot.state)
        else:
            report = check_draft(target)
        if report.errors:
            codes = tuple(issue.code for issue in report.errors)
            raise DraftError("init.invalid_template", target, details=codes)
    except Exception:
        for path in sorted(created, key=lambda entry: len(entry.parts), reverse=True):
            if path.is_symlink() or path.is_file():
                path.unlink(missing_ok=True)
            elif path.is_dir():
                with suppress(OSError):
                    path.rmdir()
        raise


def adopt(root: Path) -> OperationResult | None:
    """Register a candidate, or return None for an already settled registered root.

    Initial registration still checks the whole candidate and commits only the marker.
    A repeat request verifies the marker and recovery state without scheduling maintenance.
    """
    from draft.graph import load_graph_tolerant, read_marker_snapshot
    from draft.operations import execute_plan, require_settled_operation_state, sha256_bytes

    target = resolve_draft_root(root)
    # marker 身份、before bytes、state 与观察摘要全部来自同一次 snapshot（round-15 H1）；
    # .draft/marker symlink 与非普通节点由 snapshot 读取器分类，不再有 is_file/read_bytes
    # 旁路。ENOENT -> format.missing，不得改写为 adopt.invalid_candidate。
    root_identity = target.stat(follow_symlinks=False)
    snapshot = read_marker_snapshot(target)
    state = snapshot.state
    if state.root_state is RootState.REGISTERED:
        # The managed operation observer needs the same no-follow descriptor support as recovery.
        if not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NOFOLLOW"):
            raise DraftError("adopt.already_registered", target)
        internal_identity = (target / INTERNAL_DIR).stat(follow_symlinks=False)
        require_settled_operation_state(target)
        if (
            read_marker_snapshot(target) != snapshot
            or not os.path.samestat(root_identity, target.stat(follow_symlinks=False))
            or not os.path.samestat(
                internal_identity, (target / INTERNAL_DIR).stat(follow_symlinks=False)
            )
        ):
            raise DraftError(OPERATION_EXTERNAL_CHANGE, target / MARKER_PATH)
        return None
    if (target / INTERNAL_DIR / "operation.lock").exists():
        raise DraftError("adopt.locked", target)
    # 完整候选检查（无过滤无分页）：candidate 与 registered 共享检查协议；预检查先
    # 结束独立 maintenance operation，再开始 adopt（spec §14/§16）。
    report = check_draft(target, marker_state=state, maintain_index=True)
    if report.errors:
        raise DraftError(
            "adopt.invalid_candidate",
            target,
            details=tuple(issue.code for issue in report.errors),
        )
    before_bytes = snapshot.raw_bytes
    after_bytes = marker_bytes(
        RootState.REGISTERED, state.conclusions_state, protocol=state.page_protocol
    )
    if sha256_bytes(before_bytes) == sha256_bytes(after_bytes):
        # 结构性排除 before==after：不得写入前后摘要相同的 adopt journal。
        raise DraftError(CheckCode.FORMAT_INVALID.value, target / MARKER_PATH)
    graph = load_graph_tolerant(target, marker_state=state).graph
    from draft.observations import (
        Observation,
        ObservationManifest,
        graph_observations,
        internal_protocol_observations,
    )

    # marker 由 snapshot 生成，internal_protocol_observations 已跳过 MARKER_PATH；
    # 合并后 marker 恰好一项，不能靠重复读取后 setdefault 隐藏。
    merged: dict[Path, Observation] = {}
    for observation in (
        *graph_observations(graph, marker=snapshot).entries,
        *internal_protocol_observations(graph).entries,
    ):
        merged.setdefault(observation.path, observation)
    observations = ObservationManifest(entries=tuple(merged.values()))
    plan = OperationPlan(
        kind=OperationKind.ADOPT,
        root=target,
        mutations=(
            FileMutation(
                MARKER_PATH,
                MutationKind.WRITE,
                sha256_bytes(before_bytes),
                sha256_bytes(after_bytes),
                after_bytes,
            ),
        ),
        root_state=RootState.CANDIDATE,
        observations=observations,
    )
    return execute_plan(plan)
