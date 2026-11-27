#!/usr/bin/env python3
import unittest


from step5.select_keyframes_v01 import (
    is_eligible_meta_action,
    minimum_clip_coverage_records,
    mandatory_temporal_coverage_records,
    select_with_clip_preference,
)


class SelectionRuleTests(unittest.TestCase):
    def test_deterministic(self):
        records = [
            {"anchor_id": f"a{i}", "clip_id": f"c{i % 3}"}
            for i in range(10)
        ]
        first = select_with_clip_preference(records, quota=5, bucket="x")
        second = select_with_clip_preference(records, quota=5, bucket="x")
        self.assertEqual(first, second)

    def test_prefers_distinct_clips(self):
        records = [
            {"anchor_id": "a1", "clip_id": "c1"},
            {"anchor_id": "a2", "clip_id": "c1"},
            {"anchor_id": "a3", "clip_id": "c2"},
        ]
        chosen = select_with_clip_preference(records, quota=2, bucket="y")
        self.assertEqual(len({record["clip_id"] for record in chosen}), 2)

    def test_none_quota_keeps_all(self):
        records = [
            {"anchor_id": "a1", "clip_id": "c1"},
            {"anchor_id": "a2", "clip_id": "c2"},
        ]
        self.assertEqual(
            len(select_with_clip_preference(records, quota=None, bucket="z")),
            2,
        )


    def test_unknown_actions_are_ineligible(self):
        usable = {
            "overall_quality_status": "usable",
            "lateral": {"action": "keep_direction", "quality_status": "usable"},
            "longitudinal": {"action": "maintain_speed", "quality_status": "usable"},
        }
        self.assertTrue(is_eligible_meta_action(usable))
        lateral_unknown = dict(usable, lateral={"action": "unknown", "quality_status": "unknown"})
        longitudinal_unknown = dict(usable, longitudinal={"action": "unknown", "quality_status": "unknown"})
        overall_unknown = dict(usable, overall_quality_status="unknown")
        self.assertFalse(is_eligible_meta_action(lateral_unknown))
        self.assertFalse(is_eligible_meta_action(longitudinal_unknown))
        self.assertFalse(is_eligible_meta_action(overall_unknown))

    def test_minimum_clip_coverage_adds_only_uncovered_eligible_clips(self):
        candidates = {
            "a1": {"anchor_id": "a1", "clip_id": "c1"},
            "a2": {"anchor_id": "a2", "clip_id": "c1"},
            "b1": {"anchor_id": "b1", "clip_id": "c2"},
            "c1": {"anchor_id": "c1", "clip_id": "c3"},
        }
        chosen = minimum_clip_coverage_records(
            candidates,
            {"a1", "a2", "b1"},
            {"a1"},
        )
        self.assertEqual([record["clip_id"] for record in chosen], ["c2"])
        self.assertEqual(chosen[0]["anchor_id"], "b1")


    def test_first_eligible_anchor_and_three_second_gap_are_selected(self):
        candidates = {
            "a0": {"anchor_id": "a0", "clip_id": "c1", "anchor_ns": 0},
            "a1": {"anchor_id": "a1", "clip_id": "c1", "anchor_ns": 1_000_000_000},
            "a2": {"anchor_id": "a2", "clip_id": "c1", "anchor_ns": 3_000_000_000},
            "a3": {"anchor_id": "a3", "clip_id": "c1", "anchor_ns": 6_000_000_000},
        }
        additions = mandatory_temporal_coverage_records(
            candidates, set(candidates), set(), maximum_gap_ns=3_000_000_000
        )
        self.assertEqual(
            [(row["anchor_id"], reason) for row, reason in additions],
            [
                ("a0", "first_eligible_anchor_per_clip"),
                ("a2", "maximum_selected_anchor_gap_3s"),
                ("a3", "maximum_selected_anchor_gap_3s"),
            ],
        )

    def test_existing_selection_resets_temporal_gap(self):
        candidates = {
            "a0": {"anchor_id": "a0", "clip_id": "c1", "anchor_ns": 0},
            "a1": {"anchor_id": "a1", "clip_id": "c1", "anchor_ns": 2_000_000_000},
            "a2": {"anchor_id": "a2", "clip_id": "c1", "anchor_ns": 4_000_000_000},
        }
        additions = mandatory_temporal_coverage_records(
            candidates, set(candidates), {"a1"}, maximum_gap_ns=3_000_000_000
        )
        self.assertEqual(
            [(row["anchor_id"], reason) for row, reason in additions],
            [("a0", "first_eligible_anchor_per_clip")],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
