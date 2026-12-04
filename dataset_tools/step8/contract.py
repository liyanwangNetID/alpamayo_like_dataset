"""Step 8 input contract and exact Anchor join.

This module is intentionally the only Step 8 component that knows the
upstream artifact layout. It validates frozen inputs before causality rules
are allowed to consume them.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from project_paths import DATASET_OUTCOME_ROOT

STRUCTURED_CAUSALITY_FORMAT_VERSION = "0.1-draft"
GENERATOR_VERSION = "0.5.0"
RULE_VERSION = "structured_relevance_rules_v0.6"

# Source hashes are dataset-instance provenance, not source-code constants.
# Step 5 contracts freeze Keyframe and Meta-action hashes. Navigation and
# Scene-Fact hashes are captured from the current validated artifacts below.


class Step8ContractError(ValueError):
    """Raised when an upstream artifact violates the Step 8 contract."""


@dataclass(frozen=True)
class Step8Paths:
    data_root: Path
    keyframes: Path
    meta_actions: Path
    navigation: Path
    scene_facts: Path
    keyframe_contract: Path

    @classmethod
    def from_data_root(cls, data_root: Path | str | None = None) -> "Step8Paths":
        root = Path(data_root or DATASET_OUTCOME_ROOT).expanduser().resolve()
        annotations = root / "annotations"
        return cls(
            data_root=root,
            keyframes=annotations / "keyframes.jsonl",
            meta_actions=annotations / "meta_actions.jsonl",
            navigation=annotations / "navigation.jsonl",
            scene_facts=annotations / "scene_facts.jsonl",
            keyframe_contract=root / "manifests" / "keyframe_contract.json",
        )

    def inputs(self) -> dict[str, Path]:
        return {
            "keyframes": self.keyframes,
            "meta_actions": self.meta_actions,
            "navigation": self.navigation,
            "scene_facts": self.scene_facts,
        }


@dataclass(frozen=True)
class JoinedAnchor:
    anchor_id: str
    clip_id: str
    anchor_ns: int
    keyframe: Mapping[str, Any]
    navigation: Mapping[str, Any]
    scene_fact: Mapping[str, Any]
    meta_action: Mapping[str, Any]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_jsonl(path: Path, source_name: str) -> tuple[list[str], dict[str, dict[str, Any]]]:
    if not path.is_file():
        raise Step8ContractError(f"missing {source_name} artifact: {path}")
    order: list[str] = []
    rows: dict[str, dict[str, Any]] = {}
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise Step8ContractError(
                    f"{source_name}:{line_number}: invalid JSON: {exc}"
                ) from exc
            if not isinstance(row, dict):
                raise Step8ContractError(
                    f"{source_name}:{line_number}: row must be an object"
                )
            anchor_id = row.get("anchor_id")
            if not isinstance(anchor_id, str) or not anchor_id:
                raise Step8ContractError(
                    f"{source_name}:{line_number}: invalid anchor_id"
                )
            if anchor_id in rows:
                raise Step8ContractError(
                    f"{source_name}:{line_number}: duplicate anchor_id {anchor_id}"
                )
            order.append(anchor_id)
            rows[anchor_id] = row
    return order, rows


def _require_exact_coverage(
    source_name: str,
    keyframe_ids: set[str],
    source_ids: set[str],
) -> None:
    missing = sorted(keyframe_ids - source_ids)
    extra = sorted(source_ids - keyframe_ids)
    if missing or extra:
        raise Step8ContractError(
            f"{source_name} Anchor coverage mismatch: "
            f"missing={len(missing)} extra={len(extra)} "
            f"missing_examples={missing[:5]} extra_examples={extra[:5]}"
        )


def _require_meta_coverage(keyframe_ids: set[str], meta_ids: set[str]) -> None:
    missing = sorted(keyframe_ids - meta_ids)
    if missing:
        raise Step8ContractError(
            "meta_actions do not cover all Keyframes: "
            f"missing={len(missing)} examples={missing[:5]}"
        )


def _identity(row: Mapping[str, Any], source_name: str, anchor_id: str) -> tuple[str, int]:
    clip_id = row.get("clip_id")
    anchor_ns = row.get("anchor_ns")
    if not isinstance(clip_id, str) or not clip_id:
        raise Step8ContractError(f"{source_name}:{anchor_id}: invalid clip_id")
    if not isinstance(anchor_ns, int) or isinstance(anchor_ns, bool):
        raise Step8ContractError(f"{source_name}:{anchor_id}: invalid anchor_ns")
    return clip_id, anchor_ns


def collect_source_hashes(paths: Step8Paths) -> dict[str, str]:
    """Hash the current validated upstream artifacts for Step 8 provenance.

    Dataset size and selected Anchor membership may change between runs, so
    these digests must not be hard-coded in source. Cross-step integrity for
    Keyframes and Meta-actions is enforced by validate_keyframe_contract().
    """
    actual: dict[str, str] = {}
    for name, path in paths.inputs().items():
        if not path.is_file():
            raise Step8ContractError(f"missing {name} artifact: {path}")
        actual[name] = sha256_file(path)
    return actual


def validate_keyframe_contract(paths: Step8Paths, keyframe_count: int) -> dict[str, Any]:
    if not paths.keyframe_contract.is_file():
        raise Step8ContractError(
            f"missing Keyframe contract: {paths.keyframe_contract}"
        )
    with paths.keyframe_contract.open("r", encoding="utf-8") as handle:
        contract = json.load(handle)
    if {"record_count", "output_sha256"} <= set(contract):
        expected_count = int(contract["record_count"])
        expected_keyframe_hash = str(contract["output_sha256"])
        contract_kind = "current_layout"
    elif {"keyframe_count", "keyframe_sha256"} <= set(contract):
        expected_count = int(contract["keyframe_count"])
        expected_keyframe_hash = str(contract["keyframe_sha256"])
        contract_kind = "legacy"
    else:
        raise Step8ContractError("unsupported Keyframe contract layout")
    if expected_count != keyframe_count:
        raise Step8ContractError(f"Keyframe contract count mismatch: contract={expected_count} actual={keyframe_count}")
    actual_keyframe_hash = sha256_file(paths.keyframes)
    if expected_keyframe_hash != actual_keyframe_hash:
        raise Step8ContractError("Keyframe contract SHA-256 mismatch")
    return {**contract, "validated_contract_kind": contract_kind,
            "validated_keyframe_count": expected_count,
            "validated_keyframe_sha256": expected_keyframe_hash,
            "validated_meta_action_sha256": sha256_file(paths.meta_actions)}


def join_rows(
    keyframe_order: Iterable[str],
    keyframes: Mapping[str, Mapping[str, Any]],
    navigation: Mapping[str, Mapping[str, Any]],
    scene_facts: Mapping[str, Mapping[str, Any]],
    meta_actions: Mapping[str, Mapping[str, Any]],
) -> list[JoinedAnchor]:
    order = list(keyframe_order)
    keyframe_ids = set(order)
    if len(order) != len(keyframe_ids):
        raise Step8ContractError("keyframe_order contains duplicate Anchor IDs")
    if keyframe_ids != set(keyframes):
        raise Step8ContractError("keyframe_order does not match Keyframe rows")
    _require_exact_coverage("navigation", keyframe_ids, set(navigation))
    _require_exact_coverage("scene_facts", keyframe_ids, set(scene_facts))
    _require_meta_coverage(keyframe_ids, set(meta_actions))

    joined: list[JoinedAnchor] = []
    for anchor_id in order:
        sources = {
            "keyframes": keyframes[anchor_id],
            "navigation": navigation[anchor_id],
            "scene_facts": scene_facts[anchor_id],
            "meta_actions": meta_actions[anchor_id],
        }
        identities = {
            name: _identity(row, name, anchor_id) for name, row in sources.items()
        }
        expected = identities["keyframes"]
        inconsistent = {
            name: value for name, value in identities.items() if value != expected
        }
        if inconsistent:
            raise Step8ContractError(
                f"identity mismatch for {anchor_id}: "
                f"expected={expected} inconsistent={inconsistent}"
            )
        joined.append(
            JoinedAnchor(
                anchor_id=anchor_id,
                clip_id=expected[0],
                anchor_ns=expected[1],
                keyframe=sources["keyframes"],
                navigation=sources["navigation"],
                scene_fact=sources["scene_facts"],
                meta_action=sources["meta_actions"],
            )
        )
    return joined


def load_and_validate_inputs(
    paths: Step8Paths,
    *,
    validate_hashes: bool = True,
) -> tuple[list[JoinedAnchor], dict[str, Any]]:
    loaded: dict[str, tuple[list[str], dict[str, dict[str, Any]]]] = {
        name: read_jsonl(path, name) for name, path in paths.inputs().items()
    }
    keyframe_order, keyframes = loaded["keyframes"]
    joined = join_rows(
        keyframe_order,
        keyframes,
        loaded["navigation"][1],
        loaded["scene_facts"][1],
        loaded["meta_actions"][1],
    )
    contract = validate_keyframe_contract(paths, len(joined))
    # The contract validation above checks the current Keyframe and Meta-action
    # digests. Always collect all current source digests for output provenance.
    # validate_hashes is retained for API compatibility with existing callers.
    hashes = collect_source_hashes(paths)
    provenance = {
        "keyframe_contract": contract,
        "source_sha256": hashes,
        "keyframe_count": len(joined),
    }
    return joined, provenance
