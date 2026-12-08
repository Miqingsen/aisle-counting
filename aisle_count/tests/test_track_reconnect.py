from collections import defaultdict, deque
import json
from pathlib import Path
import unittest

from aisle_count.algorithm.tracking.stable_track_manager import (
    Observation, RawTrack, StableTrack, StableTrackManager, build_stable_args,
)


class TrackReconnectTests(unittest.TestCase):
    def replay(self, rows):
        manager = StableTrackManager(build_stable_args(), fps=25)
        frames = defaultdict(list)
        for row in rows:
            x, y, w, h = (row[key] for key in ('x','y','w','h'))
            frames[row['frame']].append(Observation(row['frame'],row['raw_id'],(x-w/2,y-h/2,x+w/2,y+h/2),row['score']))
        for frame in range(min(frames),max(frames)+1):
            manager.update(frame, frames[frame])
        return manager

    def test_real_r174_keeps_own_id_and_counts_only_right_to_left(self):
        rows=json.loads((Path(__file__).parent/'fixtures/r174_reconnect.json').read_text())
        manager=self.replay(rows)
        self.assertNotEqual(manager.raw_tracks[164].stable_id, manager.raw_tracks[174].stable_id)
        crosses=[event for event in manager.events if event['event']=='line_cross']
        self.assertEqual([(e['raw_id'],e['frame'],e['direction']) for e in crosses],[(174,12207,'right_to_left')])
        self.assertEqual(manager.counts()['net_count'],1)
        self.assertFalse(any(e['event']=='reconnect' and e['raw_id']==174 for e in manager.events))

    def cached_pair(self, old_x=700, start_x=680):
        manager=StableTrackManager(build_stable_args(),fps=25)
        previous=Observation(100,1,(old_x-50,250,old_x+50,310),0.9)
        stable=StableTrack(1,None,'cache',50,100,history=[previous],last_side=1 if old_x>640 else -1,cache_since=125)
        manager.stable_tracks[1]=stable
        manager.next_stable_id=2
        observations=[Observation(110+i,2,(start_x-i*20-50,250,start_x-i*20+50,310),0.9) for i in range(41)]
        raw=RawTrack(2,110,150,consecutive_seen=41,born_in_center=True,history=deque(observations,maxlen=120))
        manager.raw_tracks[2]=raw
        return manager, stable, raw

    def test_valid_reconnect_preserves_one_crossing_across_gap(self):
        manager,stable,raw=self.cached_pair()
        manager._reconnect_candidates(150,[raw],set())
        self.assertEqual(raw.stable_id,1)
        self.assertEqual(manager.counts()['net_count'],1)
        self.assertEqual(len([e for e in manager.events if e['event']=='line_cross']),1)

    def test_valid_crossing_during_occlusion_is_still_counted(self):
        manager,stable,raw=self.cached_pair(start_x=600)
        manager._reconnect_candidates(150,[raw],set())
        self.assertEqual(raw.stable_id,1)
        self.assertEqual(manager.counts()['net_count'],1)

    def test_simultaneous_tracks_cannot_reconnect(self):
        manager,stable,raw=self.cached_pair()
        stable.history[-1]=Observation(115,1,(650,250,750,310),0.9)
        stable.last_seen=115
        manager._reconnect_candidates(150,[raw],set())
        self.assertIsNone(raw.stable_id)
        self.assertEqual(manager.counts()['net_count'],0)

    def test_far_origin_cannot_reconnect_even_after_approaching_cache(self):
        manager,stable,raw=self.cached_pair(old_x=300,start_x=1220)
        manager._reconnect_candidates(150,[raw],set())
        self.assertIsNone(raw.stable_id)

    def test_reverse_valid_reconnect_keeps_negative_count(self):
        manager,stable,raw=self.cached_pair()
        old=stable.history[0]
        stable.history[0]=Observation(old.frame_idx,old.raw_id,(1280-old.bbox[2],old.bbox[1],1280-old.bbox[0],old.bbox[3]),old.score)
        stable.last_side=-1
        raw.history=deque([Observation(o.frame_idx,o.raw_id,(1280-o.bbox[2],o.bbox[1],1280-o.bbox[0],o.bbox[3]),o.score) for o in raw.history],maxlen=120)
        manager._reconnect_candidates(150,[raw],set())
        self.assertEqual(raw.stable_id,1)
        self.assertEqual(manager.counts()['net_count'],-1)


if __name__=='__main__':
    unittest.main()
