from collections import defaultdict, deque
import json
from pathlib import Path
import unittest

from aisle_count.algorithm.tracking.stable_track_manager import (
    Observation, RawTrack, StableTrackManager, StableTrack, build_stable_args,
)


class SparseAccelerationTests(unittest.TestCase):
    def replay(self, rows):
        manager = StableTrackManager(build_stable_args(), fps=25)
        frames = defaultdict(list)
        for r in rows:
            x,y,w,h = (r[k] for k in ('x','y','w','h'))
            frames[r['frame']].append(Observation(r['frame'],r['raw_id'],(x-w/2,y-h/2,x+w/2,y+h/2),r['score']))
        for frame in range(min(frames),max(frames)+1):
            manager.update(frame,frames[frame])
        return manager

    def fixture(self):
        return json.loads((Path(__file__).parent/'fixtures/r184_r185_crossing.json').read_text())

    def test_real_two_tracks_each_count_once(self):
        manager = self.replay(self.fixture())
        events = [e for e in manager.events if e['event']=='line_cross']
        self.assertEqual([(e['raw_id'],e['frame'],e['direction']) for e in events],
                         [(184,13069,'right_to_left'),(185,13076,'right_to_left')])
        self.assertEqual(manager.counts()['net_count'],2)
        self.assertNotEqual(manager.raw_tracks[184].stable_id, manager.raw_tracks[185].stable_id)

    def test_mirrored_tracks_each_count_once(self):
        manager = self.replay([dict(r,x=1280-r['x']) for r in self.fixture()])
        self.assertEqual(manager.counts()['net_count'],-2)
        self.assertEqual(len([e for e in manager.events if e['event']=='line_cross']),2)

    def observations(self, xs):
        return [Observation(100+i*2,900,(x-50,250,x+50,310),0.9) for i,x in enumerate(xs)]

    def raw(self, observations):
        return RawTrack(900,observations[0].frame_idx,observations[-1].frame_idx,
                        consecutive_seen=1,history=deque(observations,maxlen=120))

    def test_gradual_acceleration_is_valid(self):
        xs=[1100]
        for step in (8,11,15,20,27,36,49,66,89,120,162,200):
            xs.append(xs[-1]-step)
        manager=StableTrackManager(build_stable_args(), fps=25)
        self.assertTrue(manager._is_sparse_crossing_candidate(self.raw(self.observations(xs))))

    def test_gradual_deceleration_is_valid(self):
        xs=[1100]
        for step in (162,120,89,66,49,36,27,20,15,11,8):
            xs.append(xs[-1]-step)
        manager=StableTrackManager(build_stable_args(), fps=25)
        self.assertTrue(manager._is_sparse_crossing_candidate(self.raw(self.observations(xs))))

    def test_sudden_same_direction_crossing_jump_is_not_valid(self):
        xs=[1100,1080,1060,1040,1020,1000,400,380,360,340,320,300]
        manager=StableTrackManager(build_stable_args(), fps=25)
        self.assertFalse(manager._is_sparse_crossing_candidate(self.raw(self.observations(xs))))

    def test_reliable_suffix_counts_without_replaying_old_false_crossings(self):
        # Old 500 -> 900 discontinuity is not a real left-to-right event.
        xs=[500,900]+list(range(880,119,-40))
        observations=self.observations(xs)
        manager=StableTrackManager(build_stable_args(), fps=25)
        raw=self.raw(observations)
        manager.raw_tracks[900]=raw
        suffix=manager._sparse_crossing_history(raw)
        self.assertEqual(suffix[0].frame_idx,observations[2].frame_idx)
        manager._create_unmatched_fast_track_stables(raw.last_seen,[raw])
        events=[e for e in manager.events if e['event']=='line_cross']
        self.assertEqual([e['direction'] for e in events],['right_to_left'])
        self.assertEqual(manager.counts()['net_count'],1)
        self.assertEqual(len(manager.stable_for_raw(900).history),len(observations))

    def test_discontinuous_prefix_cannot_reconnect_to_cached_id(self):
        manager=StableTrackManager(build_stable_args(), fps=25)
        observations=self.observations([500,900]+list(range(880,119,-40)))
        raw=self.raw(observations)
        previous=Observation(90,800,(450,250,550,310),0.9)
        stable=StableTrack(1,None,'cache',50,90,history=[previous],cache_since=100,last_side=-1)
        self.assertFalse(manager._reconnect_start_compatible(raw,stable,540))


if __name__=='__main__':
    unittest.main()
