from __future__ import annotations

import json
from pathlib import Path
import unittest

from aisle_count.algorithm.tracking.stable_track_manager import Observation, StableTrackManager, build_stable_args


FIXTURE = Path(__file__).parent / 'fixtures' / 'r130_gap_crossing.json'


class GapCrossingTests(unittest.TestCase):
    def setUp(self):
        self.rows = json.loads(FIXTURE.read_text())

    def replay(self, rows=None, config=None):
        rows = self.rows if rows is None else rows
        manager = StableTrackManager(build_stable_args(config), fps=25.0)
        by_frame = {row['frame']: row for row in rows}
        for frame in range(rows[0]['frame'], rows[-1]['frame'] + 1):
            row = by_frame.get(frame)
            observations = []
            if row is not None:
                x, y, w, h = (row[key] for key in ('x', 'y', 'w', 'h'))
                observations.append(Observation(frame, row['raw_id'], (x-w/2, y-h/2, x+w/2, y+h/2), row['score']))
            manager.update(frame, observations)
        return manager

    def crosses(self, manager):
        return [event for event in manager.events if event['event'] == 'line_cross']

    def test_real_r130_counts_once_after_two_reappearance_observations(self):
        manager = self.replay()
        self.assertEqual(manager.counts()['net_count'], 1)
        self.assertEqual(manager.counts()['right_to_left'], 1)
        events = self.crosses(manager)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['raw_id'], 130)
        self.assertEqual(events[0]['frame'], 11605)
        self.assertIsNotNone(manager.stable_for_raw(130))

    def test_reverse_direction_counts_negative(self):
        rows = [dict(row, x=1280-row['x']) for row in self.rows]
        manager = self.replay(rows)
        self.assertEqual(manager.counts()['net_count'], -1)
        self.assertEqual(manager.counts()['left_to_right'], 1)

    def test_single_reappearance_is_not_enough(self):
        self.assertEqual(self.crosses(self.replay(self.rows[:-1])), [])

    def test_long_gap_is_not_promoted(self):
        rows = [dict(row, frame=row['frame']+30) if index >= 10 else row
                for index, row in enumerate(self.rows)]
        self.assertEqual(self.crosses(self.replay(rows)), [])

    def test_same_side_reappearance_does_not_count(self):
        rows = [dict(row, x=730-(index-10)*20) if index >= 10 else row
                for index, row in enumerate(self.rows)]
        self.assertEqual(self.crosses(self.replay(rows)), [])

    def test_incompatible_speed_is_not_promoted(self):
        rows = [dict(row, frame=row['frame']-10) if index >= 10 else row
                for index, row in enumerate(self.rows)]
        self.assertEqual(self.crosses(self.replay(rows)), [])

    def test_vertical_jump_is_not_promoted(self):
        rows = [dict(row, y=row['y']+250) if index >= 10 else row
                for index, row in enumerate(self.rows)]
        self.assertEqual(self.crosses(self.replay(rows)), [])

    def test_box_size_jump_is_not_promoted(self):
        rows = [dict(row, w=row['w']*3) if index >= 10 else row
                for index, row in enumerate(self.rows)]
        self.assertEqual(self.crosses(self.replay(rows)), [])

    def test_fragmented_prefix_does_not_pass_reliable_segment_requirement(self):
        rows = [dict(row, frame=row['frame']-1) if index < 5 else row
                for index, row in enumerate(self.rows)]
        self.assertEqual(self.crosses(self.replay(rows)), [])

    def test_reversed_motion_after_gap_is_not_promoted(self):
        rows = list(self.rows)
        rows[-1] = dict(rows[-1], x=90)
        self.assertEqual(self.crosses(self.replay(rows)), [])

    def test_short_gap_rule_can_be_disabled(self):
        self.assertEqual(self.crosses(self.replay(config={'fast_track_max_missing_frames':0})), [])

    def test_fast_promotion_switch_is_respected(self):
        self.assertEqual(self.crosses(self.replay(config={'enable_fast_track_promote':False})), [])

    def test_additional_frames_do_not_count_twice(self):
        rows = list(self.rows)
        rows.extend(dict(rows[-1], frame=11605+i, x=33.54-i*2) for i in range(1, 6))
        manager = self.replay(rows)
        self.assertEqual(len(self.crosses(manager)), 1)
        self.assertEqual(manager.counts()['net_count'], 1)

    def test_ordinary_continuous_crossing_is_unchanged(self):
        rows = [dict(self.rows[0], frame=100+i, x=1220-i*40) for i in range(27)]
        manager = self.replay(rows)
        self.assertEqual(len(self.crosses(manager)), 1)
        self.assertEqual(manager.counts()['net_count'], 1)


if __name__ == '__main__':
    unittest.main()
