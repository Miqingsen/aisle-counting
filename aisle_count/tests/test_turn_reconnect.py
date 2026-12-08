from collections import defaultdict
import json
from pathlib import Path
import unittest

from aisle_count.algorithm.tracking.stable_track_manager import (
    Observation, StableTrackManager, build_stable_args,
)


class TurnReconnectTests(unittest.TestCase):
    def fixture(self):
        return json.loads((Path(__file__).parent / 'fixtures/r1056_r1101_turn.json').read_text())

    def replay(self, rows=None, config=None):
        rows = self.fixture() if rows is None else rows
        manager = StableTrackManager(build_stable_args(config), fps=25)
        frames = defaultdict(list)
        for r in rows:
            x, y, w, h = (r[k] for k in ('x', 'y', 'w', 'h'))
            frames[r['frame']].append(Observation(r['frame'], r['raw_id'],
                                                 (x-w/2, y-h/2, x+w/2, y+h/2), r['score']))
        for frame in range(min(frames), max(frames)+1):
            manager.update(frame, frames[frame])
        return manager

    def recovered(self, manager):
        return [e for e in manager.events if e['raw_id'] == 1101 and e['event'] == 'line_cross']

    def assert_not_joined(self, rows=None, config=None):
        manager = self.replay(rows, config)
        self.assertIsNone(manager.stable_for_raw(1101))
        self.assertEqual(self.recovered(manager), [])

    def test_real_turn_rejoins_original_id_and_counts_return_once(self):
        manager = self.replay()
        stable = manager.stable_for_raw(1101)
        self.assertIsNotNone(stable)
        self.assertIs(stable, manager.stable_for_raw(1056))
        self.assertEqual([(e['frame'], e['direction']) for e in self.recovered(manager)],
                         [(68069, 'left_to_right')])
        events = [e for e in manager.events if e['event'] == 'reconnect_after_turn']
        self.assertEqual([(e['frame'], e['source_raw_id'], e['gap_frames']) for e in events],
                         [(68079, 1056, 14)])
        self.assertEqual({o.raw_id for o in stable.history}, {1056, 1101})
        self.assertEqual(stable.last_seen, 68086)
        self.assertIsNone(stable.cache_since)

    def test_mirrored_turn_counts_opposite_direction(self):
        manager = self.replay([dict(r, x=1280-r['x']) for r in self.fixture()])
        self.assertEqual([(e['frame'], e['direction']) for e in self.recovered(manager)],
                         [(68069, 'right_to_left')])

    def test_switch_off_preserves_old_miss(self):
        self.assert_not_joined(config={'enable_turn_reconnect': False})

    def test_fast_reconnect_switch_is_respected(self):
        self.assert_not_joined(config={'enable_fast_track_reconnect': False})

    def test_waits_until_old_sid_enters_cache(self):
        self.assert_not_joined([r for r in self.fixture() if r['frame'] <= 68078])

    def test_long_gap_rejected(self):
        self.assert_not_joined(config={'turn_reconnect_max_missing_frames': 10})

    def test_short_unconfirmed_fragment_rejected(self):
        self.assert_not_joined([r for r in self.fixture()
                                if r['raw_id'] != 1101 or r['frame'] >= 68084])

    def test_ambiguous_new_tracks_rejected(self):
        rows = self.fixture()
        rows += [dict(r, raw_id=1102, x=r['x']+5) for r in rows if r['raw_id'] == 1101]
        self.assert_not_joined(rows)

    def test_ambiguous_old_tracks_rejected(self):
        rows = self.fixture()
        rows += [dict(r, raw_id=1057, x=r['x']+5) for r in rows if r['raw_id'] == 1056]
        self.assert_not_joined(rows)

    def test_time_overlap_rejected(self):
        rows = self.fixture()
        old = [r for r in rows if r['raw_id'] == 1056][-1]
        rows.append(dict(old, frame=68070))
        self.assert_not_joined(rows)

    def test_far_vertical_lane_rejected(self):
        self.assert_not_joined([dict(r, y=r['y']+80) if r['raw_id'] == 1101 else r
                                for r in self.fixture()])

    def test_incompatible_size_rejected(self):
        self.assert_not_joined([dict(r, h=r['h']*3) if r['raw_id'] == 1101 else r
                                for r in self.fixture()])

    def test_far_origin_rejected(self):
        self.assert_not_joined([dict(r, x=r['x']+250) if r['raw_id'] == 1101 else r
                                for r in self.fixture()])

    def test_same_side_birth_rejected(self):
        self.assert_not_joined([dict(r, x=450+(r['x']-807.36)*0.2) if r['raw_id'] == 1101 else r
                                for r in self.fixture()])

    def test_old_track_moving_away_rejected(self):
        rows = self.fixture()
        for r in rows:
            if r['raw_id'] == 1056 and r['frame'] >= 68052:
                r['x'] = 650-(r['frame']-68052)*20
        self.assert_not_joined(rows)


if __name__ == '__main__':
    unittest.main()
