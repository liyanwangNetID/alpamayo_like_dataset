
"""Lossless Step 8 structured context assembly without artificial relevance links."""
from __future__ import annotations
from typing import Any, Mapping
from .contract import JoinedAnchor
VERSION_KEYS=frozenset({"schema_version","generator_version","rule_version","feature_format_version","scene_fact_format_version","navigation_format_version","label_format_version","selector_version","profiler_version"})
def clean(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k):clean(v) for k,v in value.items() if k not in VERSION_KEYS and not str(k).endswith("_version")}
    if isinstance(value,list): return [clean(v) for v in value]
    if isinstance(value,tuple): return [clean(v) for v in value]
    return value
def quality(value: Any) -> str: return value if value in {"usable","unknown"} else "unknown"
def build_structured_context(joined: JoinedAnchor) -> dict[str,Any]:
    navigation=joined.navigation.get("navigation",{}) if isinstance(joined.navigation.get("navigation"),Mapping) else {}
    scene_quality=quality((joined.scene_fact.get("quality") or {}).get("status"))
    navigation_quality=quality(navigation.get("quality_status"))
    meta_quality=quality(joined.meta_action.get("overall_quality_status"))
    if scene_quality!="usable": status,reasons="excluded",["scene_facts_quality_unknown","excluded_from_training"]
    elif meta_quality!="usable": status,reasons="unknown",["meta_action_quality_unknown"]
    elif navigation_quality!="usable": status,reasons="partial",["navigation_quality_unknown"]
    else: status,reasons="usable",[]
    excluded={"anchor_id","clip_id","anchor_ns"}
    keyframe_context={k:clean(v) for k,v in joined.keyframe.items() if k not in excluded and not k.endswith("_version")}
    return {
      "anchor_id":joined.anchor_id,"clip_id":joined.clip_id,"anchor_ns":joined.anchor_ns,
      "structured_context":{
        "keyframe_context":{"selected_by_step5":True,"selection_context":keyframe_context},
        "scene_facts":clean(joined.scene_fact),
        "navigation_intent":clean(navigation),
        "meta_action":{"lateral":clean(joined.meta_action.get("lateral",{})),"longitudinal":clean(joined.meta_action.get("longitudinal",{})),"overall_quality_status":meta_quality},
      },
      "evidence_refs":{"keyframe_anchor_id":joined.anchor_id,"navigation_anchor_id":joined.anchor_id,"scene_fact_anchor_id":joined.anchor_id,"meta_action_anchor_id":joined.anchor_id},
      "quality":{"status":status,"training_eligible":status in {"usable","partial"},"source_quality":{"navigation":navigation_quality,"scene_facts":scene_quality,"meta_action":meta_quality},"reasons":reasons},
    }
