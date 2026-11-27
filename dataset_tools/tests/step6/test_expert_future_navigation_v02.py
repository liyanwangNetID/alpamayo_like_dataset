#!/usr/bin/env python3
import unittest
from step6.generate_expert_future_navigation_v01 import (
    VALID_ACTIONS, VALID_QUALITY, classify_heading,
)


class NavigationV04ContractTests(unittest.TestCase):
    def test_exact_four_usable_actions(self):
        self.assertEqual(VALID_ACTIONS, {'follow_road', 'straight', 'left', 'right'})
        self.assertEqual(VALID_QUALITY, {'usable', 'unavailable'})

    def test_straight_crossing_from_road_level_geometry(self):
        points = [(0.0, 0.0), (0.0, 6.0), (0.0, 12.0), (0.5, 18.0), (1.0, 25.0)]
        action, angle, _ = classify_heading(points, 2)
        self.assertEqual(action, 'straight')
        self.assertLess(abs(angle), 20.0)

    def test_right_crossing_from_road_level_geometry(self):
        points = [(0.0, 0.0), (0.0, 6.0), (0.0, 12.0), (5.0, 15.0), (12.0, 15.0), (20.0, 15.0)]
        action, angle, _ = classify_heading(points, 2)
        self.assertEqual(action, 'right')
        self.assertLessEqual(angle, -20.0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
