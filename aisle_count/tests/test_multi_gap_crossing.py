from __future__ import annotations

import json
from collections import deque
from pathlib import Path
import unittest

from aisle_count.algorithm.tracking.stable_track_manager import Observation, RawTrack, StableTrack, StableTrackManager, build_stable_args


FIXTURE = Path(__file__).parent / 'fixtures' / 'r284_multi_gap_crossing.json'


class MultiGapCrossingTests(unittest.TestCase):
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
                x, y, w, h = (row[k] for k in ('x', 'y', 'w', 'h'))
                observations.append(Observation(frame, row['raw_id'], (x-w/2, y-h/2, x+w/2, y+h/2), row['score']))
            manager.update(frame, observations)
        return manager

    def crosses(self, manager):
        return [event for event in manager.events if event['event'] == 'line_cross']

    def test_real_r284_counts_once_with_fragmented_reappearance(self):
        manager = self.replay()
        self.assertEqual(manager.counts()['net_count'], 1)
        self.assertEqual(manager.counts()['right_to_left'], 1)
        events = self.crosses(manager)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['raw_id'], 284)
        self.assertEqual(events[0]['frame'], 16331)
        promotion = [e for e in manager.events if e['event'] == 'promote_fast_track']
        self.assertEqual(promotion[0]['frame'], 16337)

    def test_mirrored_track_counts_negative(self):
        manager = self.replay([dict(r, x=1280-r['x']) for r in self.rows])
        self.assertEqual(manager.counts()['net_count'], -1)
        self.assertEqual(len(self.crosses(manager)), 1)

    def test_first_post_crossing_observation_is_insufficient(self):
        self.assertEqual(self.crosses(self.replay([r for r in self.rows if r['frame'] <= 16331])), [])

    def test_without_proven_continuous_run_does_not_count(self):
        rows = [r for r in self.rows if r['frame'] >= 16319 or r['frame'] % 2 == 0]
        self.assertEqual(self.crosses(self.replay(rows)), [])

    def test_excessive_crossing_gap_does_not_count(self):
        rows = [dict(r, frame=r['frame']+30) if r['frame'] >= 16331 else r for r in self.rows]
        self.assertEqual(self.crosses(self.replay(rows)), [])

    def test_excessive_gap_before_crossing_discards_proof(self):
        rows = [r for r in self.rows if not 16313 <= r['frame'] <= 16321]
        self.assertEqual(self.crosses(self.replay(rows)), [])

    def test_excessive_gap_after_crossing_discards_proof(self):
        rows = [r for r in self.rows if r['frame'] <= 16331 or r['frame'] >= 16338]
        self.assertEqual(self.crosses(self.replay(rows)), [])

    def test_vertical_jump_does_not_count(self):
        rows = [dict(r, y=r['y']+150) if r['frame'] >= 16331 else r for r in self.rows]
        self.assertEqual(self.crosses(self.replay(rows)), [])

    def test_size_jump_does_not_count(self):
        rows = [dict(r, w=r['w']*3) if r['frame'] >= 16331 else r for r in self.rows]
        self.assertEqual(self.crosses(self.replay(rows)), [])

    def test_abrupt_crossing_speed_change_does_not_count(self):
        rows = [dict(r, x=r['x']-200) if r['frame'] >= 16331 else r for r in self.rows]
        self.assertEqual(self.crosses(self.replay(rows)), [])

    def test_reversed_post_crossing_motion_does_not_count(self):
        rows = [dict(r, x=510+(r['frame']-16337)*2) if r['frame'] >= 16337 else r for r in self.rows]
        self.assertEqual(self.crosses(self.replay(rows)), [])

    def test_coverage_requirement_is_respected(self):
        self.assertEqual(self.crosses(self.replay(config={'sparse_track_min_coverage': .95})), [])

    def test_missing_frame_limit_is_respected(self):
        self.assertEqual(self.crosses(self.replay(config={'fast_track_max_missing_frames': 0})), [])

    def test_short_gap_limit_is_respected(self):
        self.assertEqual(self.crosses(self.replay(config={'sparse_track_max_missing_frames': 0})), [])

    def test_promotion_switches_are_respected(self):
        for name in ('enable_fast_track_promote', 'enable_fast_track_reconnect', 'enable_sparse_track_promote'):
            with self.subTest(name=name):
                self.assertEqual(self.crosses(self.replay(config={name: False})), [])

    def test_custom_count_line(self):
        manager = self.replay(config={'line_x': 600})
        self.assertEqual(manager.counts()['net_count'], 1)
        self.assertEqual(self.crosses(manager)[0]['frame'], 16331)

    def test_rejected_prefix_is_not_counted(self):
        rows = [dict(self.rows[0], frame=16200, x=100)] + self.rows
        observations = []
        for r in rows:
            if r['frame'] > 16337:
                continue
            x, y, w, h = (r[k] for k in ('x', 'y', 'w', 'h'))
            observations.append(Observation(r['frame'], 284, (x-w/2, y-h/2, x+w/2, y+h/2), r['score']))
        raw = RawTrack(284, 16200, 16337, consecutive_seen=1, history=deque(observations, maxlen=120))
        manager = StableTrackManager(build_stable_args(), fps=25)
        manager.raw_tracks[284] = raw
        manager._create_unmatched_fast_track_stables(16337, [raw])
        self.assertEqual(len(self.crosses(manager)), 1)
        self.assertEqual(manager.counts()['net_count'], 1)
        self.assertEqual(self.crosses(manager)[0]['frame'], 16331)

    def test_discontinuous_prefix_cannot_reconnect_to_cached_id(self):
        rows = [dict(self.rows[0], frame=16200, x=100)] + self.rows
        observations = []
        for r in rows:
            x, y, w, h = (r[k] for k in ('x', 'y', 'w', 'h'))
            observations.append(Observation(r['frame'], 284, (x-w/2, y-h/2, x+w/2, y+h/2), r['score']))
        # Use the evidence at promotion, before the later unreliable last box.
        observations = [o for o in observations if o.frame_idx <= 16337]
        raw = RawTrack(284, 16200, 16337, consecutive_seen=1, history=deque(observations, maxlen=120))
        previous = Observation(16199, 200, (50, 180, 150, 240), .9)
        stable = StableTrack(1, None, 'cache', 16100, 16199, history=[previous], cache_since=16200, last_side=-1)
        manager = StableTrackManager(build_stable_args(), fps=25)
        self.assertTrue(manager._multi_gap_crossing_history(raw))
        self.assertFalse(manager._reconnect_start_compatible(raw, stable, 540))

    def test_different_raw_ids_do_not_share_evidence(self):
        rows = [dict(r, raw_id=285) if r['frame'] >= 16331 else r for r in self.rows]
        manager = self.replay(rows, {'enable_raw_fragment_reconnect': False})
        self.assertEqual(self.crosses(manager), [])


if __name__ == '__main__':
    unittest.main()
