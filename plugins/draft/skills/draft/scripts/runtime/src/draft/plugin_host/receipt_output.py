"""把已核实的证据装配为 Agent 查询调用时需要的结果。"""

from pathlib import Path

from draft.plugin_host.contracts import (
    EffectOutcome,
    EffectStatus,
    InvocationOutcome,
    MetadataEffectOutcome,
)
from draft.plugin_host.metadata_receipts import inspect_metadata_batches, metadata_batch_payload
from draft.plugin_host.publication_receipts import inspect_publications

_METADATA_FACTS = {
    "batch_confirmed": EffectStatus.UPDATED,
    "batch_unchanged": EffectStatus.UNCHANGED,
    "batch_rolled_back": EffectStatus.ROLLED_BACK,
}


def publication_payload(effect: EffectOutcome, evidence: str | None = None) -> dict[str, object]:
    status = effect.status
    reason: str | None = None
    if status is EffectStatus.UNCONFIRMED:
        if evidence == "file_write_rolled_back":
            status = EffectStatus.ROLLED_BACK
        else:
            reason = (
                "file_write_confirmed"
                if evidence == "file_write_confirmed"
                else ("insufficient_evidence")
            )
    elif status is EffectStatus.REJECTED:
        reason = effect.error
    payload: dict[str, object] = {
        "operation_id": effect.operation_id,
        "target": effect.path,
        "status": status,
    }
    if reason is not None:
        payload["reason"] = reason
    return payload


def invocation_receipt_payload(wiki: Path, receipt: InvocationOutcome) -> dict[str, object]:
    publications = {
        item["operation_id"]: item["state"] for item in inspect_publications(wiki, receipt)
    }
    batches = {
        item["operation_id"]: _METADATA_FACTS.get(str(item["state"]), EffectStatus.UNCONFIRMED)
        for item in inspect_metadata_batches(wiki, receipt)
    }
    effects: list[dict[str, object]] = []
    for effect in receipt.effects:
        item: dict[str, object]
        if isinstance(effect, EffectOutcome):
            item = {
                "kind": "publication",
                **publication_payload(effect, publications.get(effect.operation_id)),
            }
        elif isinstance(effect, MetadataEffectOutcome):
            item = {
                "kind": "metadata",
                **metadata_batch_payload(effect, batches.get(effect.operation_id, effect.status)),
            }
        else:
            item = {
                "kind": effect.kind,
                "trash_id": effect.trash_id,
                "attempt": effect.attempt,
                "status": effect.status,
            }
        effects.append(item)
    payload: dict[str, object] = {
        "invocation_id": receipt.invocation_id,
        "plugin_id": receipt.plugin_id,
        "status": receipt.status,
        "effects": effects,
    }
    if receipt.error is not None:
        payload["error"] = {"code": receipt.error}
    return payload
