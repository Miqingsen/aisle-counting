from collections import defaultdict
import json
from pathlib import Path
import unittest

from aisle_count.algorithm.tracking.stable_track_manager import Observation, StableTrackManager, build_stable_args


class SparseTrackTests(unittest.TestCase):
    def setUp(self):
        self.rows = json.loads((Path(__file__).parent / 'fixtures/r167_sparse_crossing.json').read_text())

    def replay(self, rows=None, config=None):
        rows = self.rows if rows is None else rows
        manager = StableTrackManager(build_stable_args(config), fps=25)
        frames = defaultdict(list)
        for r in rows:
            x,y,w,h = (r[k] for k in ('x','y','w','h'))
            frames[r['frame']].append(Observation(r['frame'],r['raw_id'],(x-w/2,y-h/2,x+w/2,y+h/2),r['score']))
        for frame in range(min(frames),max(frames)+1):
            manager.update(frame,frames[frame])
        return manager

    def crosses(self, manager):
        return [e for e in manager.events if e['event']=='line_cross']

    def test_real_r167_counts_one_left_to_right_crossing(self):
        manager=self.replay()
        self.assertEqual(manager.counts()['net_count'],-1)
        self.assertIsNotNone(manager.stable_for_raw(167))
        self.assertEqual([(e['raw_id'],e['frame'],e['direction']) for e in self.crosses(manager)],[(167,12621,'left_to_right')])

    def test_mirrored_motion_counts_right_to_left(self):
        manager=self.replay([dict(r,x=1280-r['x']) for r in self.rows])
        self.assertEqual(manager.counts()['net_count'],1)
        self.assertEqual(len(self.crosses(manager)),1)

    def test_confirmation_needs_two_observations_on_new_side(self):
        self.assertEqual(self.crosses(self.replay(self.rows[:8])),[])

    def test_promotion_waits_for_ten_actual_observations(self):
        self.assertEqual(self.crosses(self.replay(self.rows[:9])),[])
        self.assertEqual(len(self.crosses(self.replay(self.rows[:10], {'sparse_track_min_coverage':0.4}))),1)

    def test_real_track_waits_until_coverage_reaches_half(self):
        self.assertEqual(self.crosses(self.replay(self.rows[:12])),[])
        self.assertEqual(len(self.crosses(self.replay(self.rows[:13]))),1)

    def test_disabling_sparse_channel_preserves_old_behavior(self):
        self.assertEqual(self.crosses(self.replay(config={'enable_sparse_track_promote':False})),[])

    def test_fast_promotion_switch_remains_effective(self):
        self.assertEqual(self.crosses(self.replay(config={'enable_fast_track_promote':False})),[])

    def test_insufficient_coverage_does_not_promote(self):
        self.assertEqual(self.crosses(self.replay(config={'sparse_track_min_coverage':0.9})),[])

    def test_long_gap_discards_earlier_evidence(self):
        rows=[dict(r,frame=r['frame']+20) if i>=7 else r for i,r in enumerate(self.rows[:10])]
        self.assertEqual(self.crosses(self.replay(rows)),[])

    def test_same_side_motion_does_not_count(self):
        rows=[dict(r,x=50+(r['x']-164.2)*0.4) for r in self.rows]
        self.assertEqual(self.crosses(self.replay(rows)),[])

    def test_too_small_displacement_does_not_promote(self):
        rows=[dict(r,x=600+(r['x']-164.2)*0.15) for r in self.rows]
        self.assertEqual(self.crosses(self.replay(rows)),[])

    def test_speed_spike_is_rejected(self):
        rows=list(self.rows[:10]);rows[5]=dict(rows[5],x=680)
        self.assertEqual(self.crosses(self.replay(rows)),[])

    def test_reversing_motion_is_rejected(self):
        rows=list(self.rows[:10]);rows[5]=dict(rows[5],x=300)
        self.assertEqual(self.crosses(self.replay(rows)),[])

    def test_box_jump_cannot_bridge_old_and_new_segments(self):
        rows=[dict(r,w=r['w']*3) if i>=7 else r for i,r in enumerate(self.rows[:10])]
        self.assertEqual(self.crosses(self.replay(rows)),[])

    def test_vertical_jump_cannot_bridge_segments(self):
        rows=[dict(r,y=r['y']+150) if i>=7 else r for i,r in enumerate(self.rows[:10])]
        self.assertEqual(self.crosses(self.replay(rows)),[])

    def test_different_raw_ids_cannot_pool_observations(self):
        rows=[dict(r,raw_id=168) if i>=7 else r for i,r in enumerate(self.rows[:10])]
        self.assertEqual(self.crosses(self.replay(rows)),[])

    def test_custom_count_line_is_respected(self):
        events=self.crosses(self.replay(config={'line_x':700}))
        self.assertEqual(len(events),1)
        self.assertEqual(events[0]['frame'],12624)


if __name__=='__main__':
    unittest.main()
