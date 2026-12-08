from collections import defaultdict
import json
from pathlib import Path
import unittest

from aisle_count.algorithm.tracking.stable_track_manager import (
    Observation, StableTrackManager, build_stable_args,
)


class RawFragmentReconnectTests(unittest.TestCase):
    def fixture(self):
        return json.loads((Path(__file__).parent / 'fixtures/r1000_r1004_fragment_crossing.json').read_text())

    def replay(self, rows=None, config=None):
        rows = self.fixture() if rows is None else rows
        manager = StableTrackManager(build_stable_args(config), fps=25)
        frames = defaultdict(list)
        for row in rows:
            x, y, w, h = (row[key] for key in ('x', 'y', 'w', 'h'))
            frames[row['frame']].append(Observation(
                row['frame'], row['raw_id'], (x-w/2, y-h/2, x+w/2, y+h/2), row['score']))
        for frame in range(min(frames), max(frames)+1):
            manager.update(frame, frames[frame])
        return manager

    def crosses(self, manager):
        return [e for e in manager.events if e['event'] == 'line_cross']

    def test_real_round_trip_restores_missing_forward_crossing(self):
        manager = self.replay()
        self.assertIs(manager.stable_for_raw(1000), manager.stable_for_raw(1004))
        self.assertEqual([(e['raw_id'], e['frame'], e['direction']) for e in self.crosses(manager)],
                         [(1004, 64077, 'right_to_left'), (1004, 64209, 'left_to_right')])
        self.assertEqual(manager.counts()['net_count'], 0)
        joined = [e for e in manager.events if e['event'] == 'promote_raw_fragment']
        self.assertEqual([(e['frame'], e['source_raw_id'], e['gap_frames']) for e in joined],
                         [(64079, 1000, 9)])

    def test_mirrored_round_trip(self):
        manager = self.replay([dict(r, x=1280-r['x']) for r in self.fixture()])
        self.assertEqual([e['direction'] for e in self.crosses(manager)],
                         ['left_to_right', 'right_to_left'])
        self.assertEqual(manager.counts()['net_count'], 0)

    def test_old_behavior_is_reproduced_with_switch_off(self):
        manager = self.replay(config={'enable_raw_fragment_reconnect': False})
        self.assertEqual([e['direction'] for e in self.crosses(manager)], ['left_to_right'])
        self.assertEqual(manager.counts()['net_count'], -1)

    def test_no_promotion_before_confirmation(self):
        manager = self.replay([r for r in self.fixture() if r['frame'] <= 64078])
        self.assertEqual(self.crosses(manager), [])
        self.assertIsNone(manager.stable_for_raw(1004))

    def test_one_sided_birth_does_not_invent_forward_crossing(self):
        manager = self.replay([r for r in self.fixture() if r['raw_id'] == 1004])
        self.assertEqual([e['direction'] for e in self.crosses(manager)], ['left_to_right'])

    def assert_not_joined(self, rows, config=None):
        manager = self.replay(rows, config)
        self.assertFalse(any(e['event'] == 'promote_raw_fragment' for e in manager.events))
        self.assertFalse(any(e['direction'] == 'right_to_left' for e in self.crosses(manager)))

    def test_simultaneously_observed_source_cannot_join(self):
        rows = self.fixture()
        rows.append(dict(rows[6], frame=64076))
        self.assert_not_joined(rows)

    def test_ambiguous_source_is_rejected(self):
        rows = self.fixture()
        rows += [dict(r, raw_id=999, x=r['x']+5) for r in rows if r['raw_id'] == 1000]
        self.assert_not_joined(rows)

    def test_ambiguous_destination_is_rejected(self):
        rows = self.fixture()
        rows += [dict(r, raw_id=1005, x=r['x']+5) for r in rows if r['raw_id'] == 1004]
        self.assert_not_joined(rows)

    def test_long_gap_is_rejected(self):
        self.assert_not_joined(self.fixture(), {'raw_fragment_max_missing_frames': 5})

    def test_different_vertical_lane_is_rejected(self):
        self.assert_not_joined([dict(r, y=r['y']+80) if r['raw_id'] == 1000 else r
                                for r in self.fixture()])

    def test_wrong_predicted_position_is_rejected(self):
        self.assert_not_joined([dict(r, x=r['x']+200) if r['raw_id'] == 1000 else r
                                for r in self.fixture()])

    def test_box_size_discontinuity_is_rejected(self):
        self.assert_not_joined([dict(r, w=r['w']*3) if r['raw_id'] == 1000 else r
                                for r in self.fixture()])

    def test_reverse_motion_before_gap_is_rejected(self):
        self.assert_not_joined([dict(r, x=2000-r['x']) if r['raw_id'] == 1000 else r
                                for r in self.fixture()])

    def test_fast_promotion_switch_is_respected(self):
        self.assert_not_joined(self.fixture(), {'enable_fast_track_promote': False})


if __name__ == '__main__':
    unittest.main()
