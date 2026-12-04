
from step8.context import build_structured_context
from step8.contract import JoinedAnchor
def joined(navq="usable",sceneq="usable",metaq="usable"):
 a="test_clip_001_10"
 return JoinedAnchor(a,"test_clip_001",10,{"anchor_id":a,"clip_id":"test_clip_001","anchor_ns":10,"selection_sources":["x"]},{"anchor_id":a,"clip_id":"test_clip_001","anchor_ns":10,"navigation":{"action":"straight","quality_status":navq}},{"anchor_id":a,"clip_id":"test_clip_001","anchor_ns":10,"road_context":{"type":"lane_following","road_curvature":{"type":"straight","quality_status":"usable"}},"actor_context":{"lead_actors":[],"left_nearby_actors":[],"right_nearby_actors":[]},"quality":{"status":sceneq}},{"anchor_id":a,"clip_id":"test_clip_001","anchor_ns":10,"overall_quality_status":metaq,"lateral":{"action":"keep_direction","quality_status":metaq},"longitudinal":{"action":"maintain_speed","quality_status":metaq}})
def test_context_has_no_links_and_preserves_sources():
 r=build_structured_context(joined()); c=r['structured_context']; assert set(c)=={'keyframe_context','scene_facts','navigation_intent','meta_action'}; assert 'links' not in str(c); assert c['scene_facts']['road_context']['road_curvature']['type']=='straight'
def test_quality_semantics():
 assert build_structured_context(joined())['quality']['status']=='usable'; assert build_structured_context(joined(navq='unknown'))['quality']['status']=='partial'; assert build_structured_context(joined(sceneq='unknown'))['quality']['status']=='excluded'; assert build_structured_context(joined(metaq='unknown'))['quality']['status']=='unknown'
