#!/usr/bin/env python3
"""Current-artifact metadata helpers shared by Step 1-6."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

VERSION_METADATA_KEYS = frozenset(('anchor_format_version', 'anchor_selector_version', 'contract_version', 'feature_format_version', 'generator_version', 'keyframe_format_version', 'label_format_version', 'manifest_builder_version', 'manifest_version', 'navigation_format_version', 'producer_version', 'rule_version', 'schema_version', 'selector_version'))


def strip_version_metadata(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            key: strip_version_metadata(child)
            for key, child in value.items()
            if key not in VERSION_METADATA_KEYS
            and not key.endswith("_format_version")
            and not key.endswith("_generator_version")
            and not key.endswith("_rule_version")
            and not key.endswith("_selector_version")
        }
    if isinstance(value, list):
        return [strip_version_metadata(child) for child in value]
    if isinstance(value, tuple):
        return [strip_version_metadata(child) for child in value]
    return value


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def minimal_contract(*, record_count: int, input_sha256: Any, output_sha256: str) -> dict[str, Any]:
    return {
        "record_count": int(record_count),
        "input_sha256": input_sha256,
        "output_sha256": str(output_sha256),
    }


def current_json_dumps(value: Any, **kwargs: Any) -> str:
    return json.dumps(strip_version_metadata(value), **kwargs)
