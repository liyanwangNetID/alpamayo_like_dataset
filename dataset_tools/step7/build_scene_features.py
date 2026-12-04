#!/usr/bin/env python3
"""Build Step 7I-7K Scene-Fact feature rows with progress and ETA."""
from __future__ import annotations
from artifact_contracts import strip_version_metadata
import hashlib, json, os, time
from project_paths import DATASET_RAW_ROOT, ANNOTATION_ROOT, INTERMEDIATE_ROOT
from step2.clip_reader import DrivingClipReader
from step7.scene_facts import assemble_scene_fact_feature_row
from step7.scene_facts import summarize_scene_fact_feature_rows
from step7.scene_facts import compute_snapshot_actor_geometries

KEYFRAMES = ANNOTATION_ROOT / "keyframes.jsonl"
EGO_ROAD = INTERMEDIATE_ROOT / "ego_road_features.jsonl"
ROLES = INTERMEDIATE_ROOT / "actor_role_selection.jsonl"
OUTPUT = INTERMEDIATE_ROOT / "scene_fact_features.jsonl"
SUMMARY = ANNOTATION_ROOT / "scene_fact_features_summary.json"


def read_jsonl(path):
    with path.open("r", encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


def unique_by_anchor(rows, name):
    result = {}
    for row in rows:
        anchor = str(row["anchor_id"])
        if anchor in result:
            raise ValueError(f"duplicate {name} Anchor: {anchor}")
        result[anchor] = row
    return result


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def duration_text(seconds):
    seconds = max(0, int(round(seconds)))
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def progress(completed, total, started):
    elapsed = time.monotonic() - started
    rate = completed / elapsed if elapsed else 0.0
    eta = (total - completed) / rate if rate else 0.0
    print(
        f"[Step 7I-7K] {completed}/{total} Keyframes | {100.0*completed/total:5.1f}% | "
        f"elapsed {duration_text(elapsed)} | rate {rate:.2f} Keyframes/s | ETA {duration_text(eta)}",
        flush=True,
    )


def main():
    started = time.monotonic()
    print("[Step 7I-7K:load] reading Keyframes, Ego road, and role selections", flush=True)
    keyframes = sorted(read_jsonl(KEYFRAMES), key=lambda row: (
        str(row["clip_id"]), int(row["anchor_ns"]), str(row["anchor_id"])
    ))
    ego_road = unique_by_anchor(read_jsonl(EGO_ROAD), "Ego road")
    roles = unique_by_anchor(read_jsonl(ROLES), "role selection")
    expected = {str(row["anchor_id"]) for row in keyframes}
    if set(ego_road) != expected or set(roles) != expected:
        raise ValueError("7I-7K Anchor inputs do not close to Keyframes")
    # Keyframes are sorted by clip_id. Keep only the active reader;
    # caching all Clip readers retains every parsed Ego/Actor index and grows
    # linearly until the process is killed by the 32 GiB memory limit.
    current_clip_id = None
    reader = None
    rows = []
    temporary = OUTPUT.with_suffix(".jsonl.tmp")
    last_progress = started
    with temporary.open("w", encoding="utf-8") as output:
        for index, keyframe in enumerate(keyframes, start=1):
            anchor = str(keyframe["anchor_id"])
            clip = str(keyframe["clip_id"])
            anchor_ns = int(keyframe["anchor_ns"])
            if clip != current_clip_id:
                reader = DrivingClipReader(DATASET_RAW_ROOT / clip)
                current_clip_id = clip
            if reader is None:
                raise RuntimeError("active Clip reader was not initialized")
            ego = reader.get_recorded_ego_state_at_or_before(anchor_ns)
            actors = reader.get_actors_at(anchor_ns)
            if ego is None or ego.stamp_ns != anchor_ns or actors is None or actors.stamp_ns != anchor_ns:
                raise RuntimeError(f"exact current data unavailable: {anchor}")
            role_selection = roles[anchor]
            reference_ego_speed_mps = float(
                role_selection["roles"]["selection_context"][
                    "reference_ego_speed_mps"
                ]
            )
            geometries = {
                feature.track_id: {"track_id": feature.track_id, **feature.to_dict()}
                for feature in compute_snapshot_actor_geometries(
                    actors.message,
                    recorded_ego_message=ego.message,
                    ego_speed_mps=reference_ego_speed_mps,
                )
            }
            row = assemble_scene_fact_feature_row(
                keyframe=keyframe,
                ego_road=ego_road[anchor],
                role_selection=role_selection,
                current_geometry_by_track_id=geometries,
            )
            output.write(json.dumps(strip_version_metadata(row), ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")
            rows.append(row)
            now = time.monotonic()
            if index == len(keyframes) or index % 100 == 0 or now - last_progress >= 10.0:
                progress(index, len(keyframes), started)
                last_progress = now
    os.replace(temporary, OUTPUT)
    report = summarize_scene_fact_feature_rows(keyframes=keyframes, rows=rows)
    report.update({
        "output_path": str(OUTPUT),
        "output_sha256": digest(OUTPUT),
        "elapsed_seconds": time.monotonic() - started,
        "source_ego_road_path": str(EGO_ROAD),
        "source_role_selection_path": str(ROLES),
        "future_data_used": False,
    })
    temporary_summary = SUMMARY.with_suffix(".json.tmp")
    temporary_summary.write_text(json.dumps(strip_version_metadata(report), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary_summary, SUMMARY)
    print("Step 7I-7K Scene-Fact feature export")
    print("keyframes:", report["keyframe_count"])
    print("road contexts:", report["road_context_type_counts"])
    print("quality statuses:", report["quality_status_counts"])
    print("selected actors:", report["selected_actor_counts"])
    print("sha256:", report["output_sha256"])
    print("elapsed:", duration_text(report["elapsed_seconds"]))
    print("output:", OUTPUT)
    print("summary:", SUMMARY)
    print("PASS: Step 7I-7K features exported from current and past evidence only.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
