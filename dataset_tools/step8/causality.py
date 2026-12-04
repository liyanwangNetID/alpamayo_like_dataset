"""Structured decision context with predefined fact-to-control relevance."""
from __future__ import annotations
from typing import Any, Mapping
from .contract import GENERATOR_VERSION, RULE_VERSION, STRUCTURED_CAUSALITY_FORMAT_VERSION, JoinedAnchor


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _quality(value: Any) -> str:
    return value if value in {"usable", "unknown"} else "unknown"


def _node(node_id: str, node_type: str, value: Mapping[str, Any], source_ref: str) -> dict[str, Any]:
    return {"node_id": node_id, "node_type": node_type, "value": dict(value), "source_ref": source_ref}


def _link(source: str, target: str, rule_id: str) -> dict[str, Any]:
    return {
        "link_id": "",
        "source_node_id": source,
        "target_node_id": target,
        "relation": "relevant_to",
        "confidence": "defined",
        "rule_id": rule_id,
        "reasons": [],
    }


def _keyframe_value(keyframe: Mapping[str, Any]) -> dict[str, Any]:
    excluded = {"anchor_id", "clip_id", "anchor_ns", "keyframe_format_version", "generator_version", "rule_version"}
    return {
        "selected_by_step5": True,
        "selection_context": {str(key): value for key, value in keyframe.items() if key not in excluded},
    }


def _road_value(road: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "type": road.get("type", "unknown"),
        "intersection_proximity": road.get("intersection_proximity", "unknown"),
        "stop_line_proximity": road.get("stop_line_proximity", "unknown"),
        "yield_line_proximity": road.get("yield_line_proximity", "unknown"),
        "reasons": list(road.get("reasons", ())),
        "quality_status": _quality(road.get("quality_status")),
    }


def _actor_value(actor: Mapping[str, Any], role: str) -> dict[str, Any]:
    return {
        "actor_ref": {
            "scene_role": role,
            "role_rank": actor.get("role_rank"),
            "track_id": actor.get("track_id"),
        },
        "actor_class": actor.get("actor_class"),
        "relative_position": actor.get("relative_position"),
        "relative_distance": actor.get("relative_distance"),
        "distance_trend": actor.get("distance_trend"),
        "relative_speed_category": actor.get("relative_speed_category"),
        "lane_direction_relation": actor.get("lane_direction_relation", "unknown"),
        "quality_status": _quality(actor.get("quality_status")),
    }


def build_structured_causality(joined: JoinedAnchor) -> dict[str, Any]:
    navigation = _mapping(joined.navigation.get("navigation"))
    scene = joined.scene_fact
    road = _mapping(scene.get("road_context"))
    actor_context = _mapping(scene.get("actor_context"))
    meta = joined.meta_action
    lateral_data = _mapping(meta.get("lateral"))
    longitudinal_data = _mapping(meta.get("longitudinal"))

    navigation_quality = _quality(navigation.get("quality_status"))
    scene_quality = _quality(_mapping(scene.get("quality")).get("status"))
    meta_quality = _quality(meta.get("overall_quality_status"))

    nodes = [
        _node("keyframe_context", "keyframe_context", _keyframe_value(joined.keyframe), "keyframes.jsonl"),
        _node("navigation_intent", "navigation_intent", {
            "action": navigation.get("action", "unknown"),
            "quality_status": navigation_quality,
        }, "navigation.jsonl"),
        _node("decision_longitudinal", "longitudinal_decision", {
            "action": longitudinal_data.get("action", "unknown"),
            "quality_status": _quality(longitudinal_data.get("quality_status")),
        }, "meta_actions.jsonl"),
        _node("decision_lateral", "lateral_decision", {
            "action": lateral_data.get("action", "unknown"),
            "quality_status": _quality(lateral_data.get("quality_status")),
        }, "meta_actions.jsonl"),
        _node("road_context", "road_context", _road_value(road), "scene_facts.jsonl"),
    ]

    # Human-defined relevance assignment. Step 8 does not infer a mechanism.
    links = [
        _link("navigation_intent", "decision_lateral", "navigation_is_lateral_context_v01"),
        _link("road_context", "decision_lateral", "road_context_is_lateral_context_v01"),
        _link("road_context", "decision_longitudinal", "road_context_is_longitudinal_context_v01"),
    ]

    role_specs = (
        ("lead_actors", "lead", "decision_longitudinal", "lead_actor_is_longitudinal_context_v01"),
        ("left_nearby_actors", "left", "decision_lateral", "left_actor_is_lateral_context_v01"),
        ("right_nearby_actors", "right", "decision_lateral", "right_actor_is_lateral_context_v01"),
    )
    for list_name, role, target, rule_id in role_specs:
        actors = actor_context.get(list_name, [])
        if not isinstance(actors, list):
            continue
        for fallback_rank, actor in enumerate(actors, 1):
            if not isinstance(actor, Mapping):
                continue
            rank = actor.get("role_rank") if isinstance(actor.get("role_rank"), int) else fallback_rank
            node_id = f"actor_{role}_{rank}"
            nodes.append(_node(node_id, "actor_state", _actor_value(actor, role), "scene_facts.jsonl"))
            links.append(_link(node_id, target, rule_id))

    nodes.sort(key=lambda item: item["node_id"])
    links.sort(key=lambda item: (item["target_node_id"], item["source_node_id"], item["rule_id"]))
    for index, link in enumerate(links, 1):
        link["link_id"] = f"link_{index:03d}"

    # Training eligibility is determined only by frozen source quality.
    # Scene Facts unknown is excluded outright. Partial has exactly one meaning:
    # Meta-action usable and Navigation unknown, with usable Scene Facts.
    if scene_quality != "usable":
        status = "excluded"
        reasons = ["scene_facts_quality_unknown", "excluded_from_training"]
    elif meta_quality != "usable":
        status = "unknown"
        reasons = ["meta_action_quality_unknown"]
    elif navigation_quality != "usable":
        status = "partial"
        reasons = ["navigation_quality_unknown"]
    else:
        status = "usable"
        reasons = []

    return {
        "structured_causality_format_version": STRUCTURED_CAUSALITY_FORMAT_VERSION,
        "generator_version": GENERATOR_VERSION,
        "rule_version": RULE_VERSION,
        "anchor_id": joined.anchor_id,
        "clip_id": joined.clip_id,
        "anchor_ns": joined.anchor_ns,
        "structured_coc": {"nodes": nodes, "links": links},
        "evidence_refs": {
            "keyframe_anchor_id": joined.anchor_id,
            "navigation_anchor_id": joined.anchor_id,
            "scene_fact_anchor_id": joined.anchor_id,
            "meta_action_anchor_id": joined.anchor_id,
        },
        "quality": {
            "status": status,
            "training_eligible": status in {"usable", "partial"},
            "source_quality": {
                "navigation": navigation_quality,
                "scene_facts": scene_quality,
                "meta_action": meta_quality,
            },
            "reasons": reasons,
        },
        "source_versions": {
            "navigation_format_version": joined.navigation.get("navigation_format_version"),
            "scene_fact_format_version": joined.scene_fact.get("scene_fact_format_version"),
            "meta_action_format_version": joined.meta_action.get("label_format_version"),
        },
    }
