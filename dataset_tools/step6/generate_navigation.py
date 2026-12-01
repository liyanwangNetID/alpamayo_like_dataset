#!/usr/bin/env python3
"""Step 6 v0.4: multi-level, quality-aware expert Navigation.

A junction is detected from lane-linked wait lines first, branching topology
second, and trajectory/road geometry fallback third. A road-level instruction
is emitted only after the expert future fully crosses the junction. A vehicle
stopped at a controlled junction without an observed exit is retained with
a valid unknown Navigation label; unavailable is reserved for missing or
unusable source data.
"""
from __future__ import annotations
from artifact_contracts import current_json_dumps, strip_version_metadata

import argparse
import hashlib
import json
import math
import os
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from project_paths import DATASET_RAW_ROOT, ANNOTATION_ROOT, REPORT_ROOT
from step2.clip_reader import DrivingClipReader
from step2.vector_map_reader import VectorMapReader
from step4.lane_matcher import LaneMatcher, trajectory_poses_from_gt_points

FORMAT_VERSION = '0.4-draft'
GENERATOR_VERSION = '0.4.0'
RULE_VERSION = 'multilevel_expert_navigation_rules_v0.4.0'
HISTORY_HORIZON_NS = 8_000_000_000
FUTURE_HORIZON_NS = 8_000_000_000
VALID_ACTIONS = frozenset({'follow_road', 'straight', 'left', 'right', 'unknown', 'unavailable'})
VALID_QUALITY = frozenset({'usable', 'unknown', 'unavailable'})
TURN_THRESHOLD_DEG = 20.0
MIN_POST_JUNCTION_DISTANCE_M = 8.0
MIN_PRE_JUNCTION_DISTANCE_M = 5.0
WAIT_LINE_APPROACH_DISTANCE_M = 6.0
CONTROL_ZONE_RADIUS_M = 40.0
CONTROL_ZONE_MIN_WAIT_LINES = 2
STOPPED_FINAL_WINDOW_SEC = 1.0
STOPPED_FINAL_DISPLACEMENT_M = 0.5
MIN_OBSERVED_FUTURE_PROGRESS_M = 1.0
GEOMETRY_FALLBACK_MIN_TURN_DEG = 30.0
TEXT = {
    'follow_road': 'Continue along the current road.',
    'straight': 'Go straight through the upcoming intersection.',
    'left': 'Turn left at the upcoming intersection.',
    'right': 'Turn right at the upcoming intersection.',
}

ROOT = DATASET_RAW_ROOT
DEFAULT_KEYFRAMES = ANNOTATION_ROOT / 'keyframes.jsonl'
DEFAULT_OUTPUT = ANNOTATION_ROOT / 'navigation.jsonl'
DEFAULT_SUMMARY = REPORT_ROOT / 'navigation_summary.json'


def normalize_angle(value: float) -> float:
    return (float(value) + math.pi) % (2 * math.pi) - math.pi


def xy(point: Any) -> tuple[float, float]:
    if isinstance(point, Mapping):
        return float(point["x"]), float(point["y"])
    if isinstance(point, (tuple, list)) and len(point) >= 2:
        return float(point[0]), float(point[1])
    return float(point.x), float(point.y)


def distance(a: Any, b: Any) -> float:
    ax, ay = xy(a); bx, by = xy(b)
    return math.hypot(bx - ax, by - ay)


def cumulative_distances(points: Sequence[Any]) -> list[float]:
    values = [0.0]
    for first, second in zip(points, points[1:]):
        values.append(values[-1] + distance(first, second))
    return values


def robust_heading(points: Sequence[Any], start_m: float, end_m: float) -> float | None:
    if len(points) < 2 or end_m <= start_m:
        return None
    cumulative = cumulative_distances(points)
    selected = [point for point, arc in zip(points, cumulative) if start_m <= arc <= end_m]
    if len(selected) < 2:
        return None
    x0, y0 = xy(selected[0]); x1, y1 = xy(selected[-1])
    if math.hypot(x1 - x0, y1 - y0) < 2.0:
        return None
    return math.atan2(y1 - y0, x1 - x0)


def point_segment_distance(point: Any, first: Any, second: Any) -> float:
    px, py = xy(point); ax, ay = xy(first); bx, by = xy(second)
    dx, dy = bx - ax, by - ay
    denom = dx * dx + dy * dy
    if denom <= 1e-12:
        return math.hypot(px - ax, py - ay)
    ratio = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / denom))
    return math.hypot(px - (ax + ratio * dx), py - (ay + ratio * dy))


def orientation(a: Any, b: Any, c: Any) -> float:
    ax, ay = xy(a); bx, by = xy(b); cx, cy = xy(c)
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def segments_cross(a: Any, b: Any, c: Any, d: Any) -> bool:
    o1 = orientation(a, b, c); o2 = orientation(a, b, d)
    o3 = orientation(c, d, a); o4 = orientation(c, d, b)
    eps = 1e-8
    return ((o1 > eps and o2 < -eps) or (o1 < -eps and o2 > eps)) and ((o3 > eps and o4 < -eps) or (o3 < -eps and o4 > eps))


def read_records(path: Path) -> list[dict[str, Any]]:
    rows = []; seen = set()
    with path.open(encoding='utf-8') as handle:
        for line_no, line in enumerate(handle, 1):
            if not line.strip():
                continue
            row = json.loads(line); anchor_id = str(row['anchor_id'])
            if anchor_id in seen:
                raise ValueError(f'duplicate Anchor at {path}:{line_no}: {anchor_id}')
            seen.add(anchor_id); rows.append(row)
    return sorted(rows, key=lambda row: (str(row['clip_id']), int(row['anchor_ns']), str(row['anchor_id'])))


def atomic_write(path: Path, text: str, force: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not force:
        raise FileExistsError(f'output exists: {path}; use --force')
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                     prefix=path.name + '.', suffix='.tmp', delete=False) as handle:
        temporary = Path(handle.name); handle.write(text); handle.flush(); os.fsync(handle.fileno())
    temporary.replace(path)


def wait_line_index(raw_map: Mapping[str, Any]) -> dict[str, tuple[dict[str, Any], tuple[dict[str, Any], ...]]]:
    lines = {str(item.get('id')): item for item in raw_map.get('wait_lines', []) if item.get('id') is not None}
    lanes_by_line: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for lane in raw_map.get('lanes', []):
        for line_id in lane.get('wait_line_ids', []):
            lanes_by_line[str(line_id)].append(lane)
    return {line_id: (line, tuple(lanes_by_line.get(line_id, []))) for line_id, line in lines.items()}


def wait_line_points(line: Mapping[str, Any]) -> tuple[Mapping[str, Any], ...]:
    points = line.get('polyline', {}).get('points', [])
    return tuple(point for point in points if isinstance(point, Mapping) and 'x' in point and 'y' in point)


def nearest_wait_line_distance(point: Any, controls: Mapping[str, Any]) -> tuple[str | None, float]:
    best_id = None; best = math.inf
    for line_id, (line, _) in controls.items():
        points = wait_line_points(line)
        for first, second in zip(points, points[1:]):
            value = point_segment_distance(point, first, second)
            if value < best:
                best, best_id = value, line_id
    return best_id, best


def wait_line_centroid(line: Mapping[str, Any]) -> tuple[float, float] | None:
    points = wait_line_points(line)
    if not points:
        return None
    coords = [xy(point) for point in points]
    return (sum(x for x, _ in coords) / len(coords),
            sum(y for _, y in coords) / len(coords))


def is_explicit_stop_wait_line(line: Mapping[str, Any]) -> bool:
    return (not bool(line.get('is_implicit', False))
            and str(line.get('wait_line_type', '')).upper() == 'STOP')


def geometric_control_zone(
    crossed_line_id: str,
    controls: Mapping[str, Any],
) -> dict[str, Any] | None:
    # Confirm a controlled junction from wait-line coordinates, not Lane IDs.
    # The crossed line must be an explicit STOP line, with at least one
    # additional wait line inside the same 40 m local control zone.
    item = controls.get(str(crossed_line_id))
    if item is None:
        return None
    line, _ = item
    if not is_explicit_stop_wait_line(line):
        return None
    center = wait_line_centroid(line)
    if center is None:
        return None
    nearby = []
    explicit = []
    for other_id, (other, _) in controls.items():
        other_center = wait_line_centroid(other)
        if other_center is None:
            continue
        separation = distance(center, other_center)
        if separation <= CONTROL_ZONE_RADIUS_M:
            nearby.append({'wait_line_id': str(other_id),
                           'distance_m': separation,
                           'is_implicit': bool(other.get('is_implicit', False)),
                           'wait_line_type': str(other.get('wait_line_type', 'UNKNOWN'))})
            if is_explicit_stop_wait_line(other):
                explicit.append(str(other_id))
    if len(nearby) < CONTROL_ZONE_MIN_WAIT_LINES:
        return None
    nearby.sort(key=lambda row: (float(row['distance_m']), str(row['wait_line_id'])))
    return {'crossed_explicit_stop_wait_line_id': str(crossed_line_id),
            'nearby_control_line_count': len(nearby),
            'nearby_explicit_stop_line_count': len(explicit),
            'nearby_control_lines': nearby}


def crossing_index(points: Sequence[Any], line: Mapping[str, Any]) -> int | None:
    line_points = wait_line_points(line)
    for index, (first, second) in enumerate(zip(points, points[1:])):
        if any(segments_cross(first, second, a, b) for a, b in zip(line_points, line_points[1:])):
            return index + 1
    return None


def linked_future_wait_lines(future_lane_sequence: Sequence[str], controls: Mapping[str, Any]) -> list[str]:
    lane_set = set(map(str, future_lane_sequence))
    result = []
    for line_id, (_, lanes) in controls.items():
        if any(str(lane.get('id')) in lane_set for lane in lanes):
            result.append(line_id)
    return result


def branch_crossings(vector_map: VectorMapReader, lane_sequence: Sequence[str]) -> list[tuple[int, str, str]]:
    result = []
    for index, (source, target) in enumerate(zip(lane_sequence, lane_sequence[1:])):
        successors = tuple(str(v) for v in vector_map.valid_related_lane_ids(str(source), 'successor'))
        if len(successors) > 1 and str(target) in successors:
            result.append((index, str(source), str(target)))
    return result


def lane_transition_indices(lane_sequence: Sequence[str], trajectory_length: int) -> dict[int, int]:
    if not lane_sequence:
        return {}
    if len(lane_sequence) == 1:
        return {0: 0}
    return {index: round(index * max(0, trajectory_length - 1) / max(1, len(lane_sequence) - 1)) for index in range(len(lane_sequence))}


def classify_heading(history_points: Sequence[Any], future_points: Sequence[Any], crossing: int) -> tuple[str | None, float | None, dict[str, Any]]:
    future_cumulative = cumulative_distances(future_points)
    if not future_cumulative or crossing >= len(future_cumulative):
        return None, None, {'reason': 'invalid_crossing_index'}

    cross_arc = future_cumulative[crossing]
    future_total = future_cumulative[-1]
    after = future_total - cross_arc

    # Use all available trajectory before the crossing, including the anchor
    # history. Avoid duplicating the anchor point shared by both ranges.
    incoming_points = list(history_points)
    future_prefix = list(future_points[:crossing + 1])
    if incoming_points and future_prefix and distance(incoming_points[-1], future_prefix[0]) <= 0.01:
        future_prefix = future_prefix[1:]
    incoming_points.extend(future_prefix)
    incoming_cumulative = cumulative_distances(incoming_points)
    before = incoming_cumulative[-1] if incoming_cumulative else 0.0

    geometry = {
        'pre_distance_m': before,
        'post_distance_m': after,
        'history_assisted_incoming_heading': True,
        'history_point_count_used': len(history_points),
        'future_prefix_point_count_used': crossing + 1,
    }
    if before < MIN_PRE_JUNCTION_DISTANCE_M or after < MIN_POST_JUNCTION_DISTANCE_M:
        geometry['reason'] = 'insufficient_pre_or_post_junction_distance'
        return None, None, geometry

    incoming = robust_heading(
        incoming_points,
        max(0.0, before - 12.0),
        max(0.0, before - 2.0),
    )

    # Keep outgoing future-only and use the final 10 m of the observed 8 s future.
    outgoing_start = max(cross_arc + 2.0, future_total - 10.0)
    outgoing_end = future_total
    outgoing = robust_heading(future_points, outgoing_start, outgoing_end)
    geometry.update({
        'outgoing_segment_start_m': outgoing_start,
        'outgoing_segment_end_m': outgoing_end,
        'outgoing_segment_length_m': outgoing_end - outgoing_start,
    })
    if incoming is None or outgoing is None:
        geometry['reason'] = 'unstable_heading_segments'
        return None, None, geometry

    angle = math.degrees(normalize_angle(outgoing - incoming))
    action = 'left' if angle >= TURN_THRESHOLD_DEG else 'right' if angle <= -TURN_THRESHOLD_DEG else 'straight'
    geometry.update({
        'incoming_heading_rad': incoming,
        'outgoing_heading_rad': outgoing,
    })
    return action, angle, geometry

def final_window_displacement(points: Sequence[Any], seconds: float = STOPPED_FINAL_WINDOW_SEC) -> float:
    if len(points) < 2:
        return 0.0
    # Complete GT is approximately dense; use the last 20% if timestamps are not exposed here.
    start = max(0, len(points) - max(2, round(len(points) * seconds / 8.0)))
    return distance(points[start], points[-1])


def matched(reader: DrivingClipReader, vector_map: VectorMapReader, start_ns: int, end_ns: int):
    window = reader.get_ego_trajectory_range(start_ns, end_ns)
    if window is None or len(window.points) < 2:
        return (), (), 0
    trajectory = trajectory_poses_from_gt_points(window.points)
    result = LaneMatcher(vector_map).match(trajectory)
    return tuple(str(v) for v in result.compressed_lane_sequence), trajectory, len(window.points)


def unavailable(source: str, reasons: list[str], history: dict[str, Any], future: dict[str, Any], evidence: dict[str, Any]) -> dict[str, Any]:
    return {'action': 'unavailable', 'text': '', 'quality_status': 'unavailable',
            'decision_source': source, 'reasons': reasons,
            'history_horizon': history, 'future_horizon': future, 'expert_evidence': evidence}


def unknown(source: str, reasons: list[str], history: dict[str, Any], future: dict[str, Any], evidence: dict[str, Any]) -> dict[str, Any]:
    return {'action': 'unknown', 'text': '', 'quality_status': 'unknown',
            'decision_source': source, 'reasons': reasons,
            'history_horizon': history, 'future_horizon': future, 'expert_evidence': evidence}


def usable(action: str, source: str, reasons: list[str], history: dict[str, Any], future: dict[str, Any], evidence: dict[str, Any]) -> dict[str, Any]:
    return {'action': action, 'text': TEXT[action], 'quality_status': 'usable',
            'decision_source': source, 'reasons': reasons,
            'history_horizon': history, 'future_horizon': future, 'expert_evidence': evidence}


def derive_one(reader: DrivingClipReader, vector_map: VectorMapReader, raw_map: Mapping[str, Any], anchor_ns: int) -> dict[str, Any]:
    history_start = max(int(reader.start_ns), anchor_ns - HISTORY_HORIZON_NS)
    future_end = min(int(reader.end_ns), anchor_ns + FUTURE_HORIZON_NS)
    history_seq, history_points, history_count = matched(reader, vector_map, history_start, anchor_ns)
    future_seq, future_points, future_count = matched(reader, vector_map, anchor_ns, future_end)
    history = {'requested_ns': HISTORY_HORIZON_NS, 'used_ns': anchor_ns - history_start,
               'clipped_to_clip_start': anchor_ns - history_start < HISTORY_HORIZON_NS,
               'trajectory_point_count': history_count}
    future = {'requested_ns': FUTURE_HORIZON_NS, 'used_ns': future_end - anchor_ns,
              'clipped_to_clip_end': future_end - anchor_ns < FUTURE_HORIZON_NS,
              'trajectory_point_count': future_count}
    evidence = {'history_lane_sequence': list(history_seq), 'future_lane_sequence': list(future_seq),
                'junction_detection_layers': [], 'crossing_complete': False}
    if len(future_points) < 2:
        return unavailable('future_trajectory_unavailable', ['future_trajectory_has_fewer_than_two_points'], history, future, evidence)

    controls = wait_line_index(raw_map)
    history_crossed_lines = {line_id for line_id, (line, _) in controls.items() if crossing_index(history_points, line) is not None}
    linked_lines = linked_future_wait_lines(future_seq, controls)
    future_line_crossings = []
    for line_id in linked_lines:
        if line_id in history_crossed_lines:
            continue
        index = crossing_index(future_points, controls[line_id][0])
        if index is not None:
            future_line_crossings.append((index, line_id))
    evidence['history_crossed_wait_line_ids'] = sorted(history_crossed_lines)
    evidence['future_linked_wait_line_ids'] = linked_lines

    # First decide whether this is an intersection. Lane topology remains
    # auxiliary because manually annotated successor/predecessor relationships and
    # LaneMatcher transitions are incomplete around connectors. A crossed explicit
    # STOP line inside a coordinate-defined multi-line control zone is sufficient
    # strong evidence of a controlled intersection. Implicit/UNKNOWN lines alone
    # remain weak evidence, which protects curved-road cases such as test_clip_949.
    candidates: list[tuple[int, str, dict[str, Any]]] = []
    future_crossed_line_ids = {line_id for _, line_id in future_line_crossings}
    if future_line_crossings:
        evidence['junction_detection_layers'].append('lane_linked_wait_line_candidate')
        evidence['crossed_lane_linked_wait_line_ids'] = sorted(future_crossed_line_ids)
        for index, line_id in sorted(future_line_crossings):
            zone = geometric_control_zone(line_id, controls)
            if zone is None:
                continue
            candidates.append((index, 'geometric_control_zone_crossing', zone))
            evidence['junction_detection_layers'].append('crossed_explicit_stop_in_geometric_control_zone')
            break

    transition_map = lane_transition_indices(future_seq, len(future_points))
    history_branch_lanes = {source for _, source, _ in branch_crossings(vector_map, history_seq)}
    for lane_index, source, target in branch_crossings(vector_map, future_seq):
        if source in history_branch_lanes:
            continue
        candidates.append((transition_map.get(lane_index + 1, 0), 'branching_lane_crossing',
                           {'branch_lane_id': source, 'actual_successor_lane_id': target}))
    if any(source == 'branching_lane_crossing' for _, source, _ in candidates):
        evidence['junction_detection_layers'].append('multiple_successor_topology_auxiliary')
        if future_line_crossings:
            evidence['junction_detection_layers'].append('wait_line_corroborated_topology')

    # Controlled-intersection approach without crossing: detect stopping at the
    # linked wait line. Keep the Keyframe and label Navigation unknown when the
    # future trajectory does not reveal a route choice.
    final_line_id, final_distance = nearest_wait_line_distance(future_points[-1], controls)
    final_displacement = final_window_displacement(future_points)
    evidence['final_nearest_wait_line_id'] = final_line_id
    evidence['final_wait_line_distance_m'] = final_distance
    evidence['final_window_displacement_m'] = final_displacement
    total_future_progress = cumulative_distances(future_points)[-1]
    evidence['total_observed_future_progress_m'] = total_future_progress

    # If the clip ends before any route choice is observed and the vehicle remains
    # stationary (or makes less than 1 m total progress), no navigation instruction
    # can be inferred. This covers stopped-at-red cases such as test_clip_1664.
    if (future['clipped_to_clip_end'] and not candidates
            and final_displacement < STOPPED_FINAL_DISPLACEMENT_M
            and total_future_progress < MIN_OBSERVED_FUTURE_PROGRESS_M):
        return unknown(
            'future_navigation_intent_not_observed_before_clip_end',
            ['future_horizon_clipped_to_clip_end',
             'vehicle_remains_stationary_until_clip_end',
             'future_navigation_intent_not_observed'],
            history, future, evidence)

    if (not candidates
            and final_line_id in linked_lines
            and final_line_id not in history_crossed_lines
            and final_line_id not in future_crossed_line_ids
            and final_distance <= WAIT_LINE_APPROACH_DISTANCE_M):
        evidence['junction_detection_layers'].append('controlled_intersection_approach')
        if final_displacement <= STOPPED_FINAL_DISPLACEMENT_M:
            return unknown('stopped_at_upcoming_intersection_without_exit',
                           ['lane_linked_wait_line_ahead', 'future_does_not_complete_intersection_crossing',
                            'expert_stops_at_control_line', 'future_navigation_intent_not_observed'],
                           history, future, evidence)
        return usable('follow_road', 'approaching_intersection_without_crossing',
                      ['lane_linked_wait_line_ahead', 'future_does_not_complete_intersection_crossing'], history, future, evidence)

    if candidates:
        crossing, layer, detail = min(candidates, key=lambda item: item[0])
        action, angle, geometry = classify_heading(history_points, future_points, crossing)
        evidence.update(detail); evidence['selected_detection_layer'] = layer
        evidence['crossing_point_index'] = crossing; evidence['road_level_turn_angle_deg'] = angle
        evidence['road_level_geometry'] = geometry
        if action is None:
            # The sample remains valid, but history plus future cannot form stable
            # incoming/outgoing directions. Preserve it as unknown, not unavailable.
            return unknown('intersection_exit_not_observed',
                           ['upcoming_intersection_detected',
                            'insufficient_stable_incoming_or_post_intersection_trajectory',
                            'future_navigation_intent_not_observed'],
                           history, future, evidence)
        evidence['crossing_complete'] = True
        return usable(action, f'complete_intersection_crossing_{layer}',
                      ['upcoming_intersection_fully_crossed', 'classified_from_incoming_outgoing_expert_heading'],
                      history, future, evidence)

    # Do not infer an intersection from a lane-linked wait line plus trajectory
    # curvature alone. Without independent branching topology, even a large heading
    # change is treated as following the natural road geometry.

    return usable('follow_road', 'no_complete_upcoming_intersection_crossing',
                  ['future_does_not_fully_cross_upcoming_intersection'], history, future, evidence)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument('--keyframe-input', type=Path, default=DEFAULT_KEYFRAMES)
    parser.add_argument('--dataset-root', type=Path, default=ROOT)
    parser.add_argument('--output', type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument('--summary-output', type=Path, default=DEFAULT_SUMMARY)
    parser.add_argument('--force', action='store_true')
    return parser.parse_args()


def main() -> int:
    args = parse_args(); keyframes = read_records(args.keyframe_input)
    readers = {}; maps = {}; raw_maps = {}; output = []
    actions = Counter(); qualities = Counter(); sources = Counter()
    for index, keyframe in enumerate(keyframes, 1):
        clip_id = str(keyframe['clip_id'])
        if clip_id not in readers:
            readers[clip_id] = DrivingClipReader(args.dataset_root / clip_id)
            raw_maps[clip_id] = readers[clip_id].get_vector_map()
            maps[clip_id] = VectorMapReader.from_dict(raw_maps[clip_id])
        navigation = derive_one(readers[clip_id], maps[clip_id], raw_maps[clip_id], int(keyframe['anchor_ns']))
        quality = navigation['quality_status']; action = navigation['action']
        if quality not in VALID_QUALITY:
            raise ValueError(f"{keyframe['anchor_id']}: invalid quality {quality}")
        if quality == 'usable' and action not in VALID_ACTIONS:
            raise ValueError(f"{keyframe['anchor_id']}: usable Navigation requires one of four actions")
        if quality == 'unavailable' and (action != 'unavailable' or navigation['text'] != ''):
            raise ValueError(f"{keyframe['anchor_id']}: unavailable Navigation requires action='unavailable' and empty text")
        output.append({'navigation_format_version': FORMAT_VERSION, 'generator_version': GENERATOR_VERSION,
                       'rule_version': RULE_VERSION, 'anchor_id': str(keyframe['anchor_id']),
                       'clip_id': clip_id, 'anchor_ns': int(keyframe['anchor_ns']),
                       'navigation': navigation,
                       'provenance': {'past_ego_trajectory_used_for_offline_navigation_label': True,
                                      'future_ego_trajectory_used_for_offline_navigation_label': True,
                                      'past_or_future_ego_trajectory_exposed_to_model': False,
                                      'wait_line_and_lane_topology_used': True,
                                      'wait_line_coordinate_geometry_primary': True,
                                      'lane_topology_used_as_auxiliary': True,
                                      'original_route_used_for_generation': False,
                                      'meta_action_used_for_generation': False},
                       'review_status': 'pending_multilevel_v0.4'})
        qualities[quality] += 1; sources[navigation['decision_source']] += 1
        actions[str(action)] += 1
        if index == 1 or index % 100 == 0 or index == len(keyframes):
            print(f'Processed {index}/{len(keyframes)} Keyframes: {clip_id}', flush=True)
    text = ''.join(current_json_dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n' for row in output)
    digest = hashlib.sha256(text.encode()).hexdigest()
    summary = {'navigation_format_version': FORMAT_VERSION, 'generator_version': GENERATOR_VERSION,
               'rule_version': RULE_VERSION, 'generated_at': datetime.now(timezone.utc).isoformat(),
               'record_count': len(output), 'valid_navigation_actions': sorted(VALID_ACTIONS),
               'action_counts': dict(actions), 'quality_status_counts': dict(qualities),
               'decision_source_counts': dict(sources), 'history_horizon_sec': 8.0,
               'future_horizon_sec': 8.0, 'output_sha256': digest}
    atomic_write(args.output, text, args.force)
    atomic_write(args.summary_output, current_json_dumps(summary, ensure_ascii=False, indent=2) + '\n', args.force)
    print('Output:', args.output); print('Summary:', args.summary_output); print('SHA-256:', digest)
    print('Records:', len(output)); print('Actions:', dict(actions)); print('Quality:', dict(qualities))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
