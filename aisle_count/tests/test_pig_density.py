"""独立密度分析的时间窗口与解码/推理衔接回归。"""
from datetime import datetime
import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts/analyze_pig_density.py'
spec = importlib.util.spec_from_file_location('pig_density', SCRIPT)
density = importlib.util.module_from_spec(spec)
spec.loader.exec_module(density)


class PigDensityTests(unittest.TestCase):
    def test_boundary_and_sampling_mean_are_not_cumulative(self):
        samples = [{'time_sec':t,'frame':i+1,'pig_count':n}
                   for i,(t,n) in enumerate([(0,8),(30,12),(60,3),(90,5)])]
        rows = density.aggregate_windows(samples,60,120)
        self.assertEqual([(r['mean_pigs'],r['max_pigs'],r['sample_count']) for r in rows],[(10,12,2),(4,5,2)])
        self.assertEqual(rows[1]['start_sec'],60)

    def test_no_samples_do_not_become_zero_density(self):
        rows = density.aggregate_windows([{'time_sec':125,'frame':3126,'pig_count':4}],60,135)
        self.assertEqual(len(rows),1)
        self.assertEqual((rows[0]['start_sec'],rows[0]['end_sec']),(120,135))

    def test_wall_clock_rolls_over_midnight(self):
        rows=density.aggregate_windows([{'time_sec':60,'frame':1501,'pig_count':2}],60,120,datetime(2026,11,3,23,59,30))
        self.assertEqual(rows[0]['wall_start'],'2026-11-04 00:00:30')

    def test_directory_has_natural_order_and_excludes_output(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);output=root/'results';output.mkdir()
            for name in ['part_10.ts','part_2.ts','notes.txt','results/preview.mp4']:
                (root/name).touch()
            self.assertEqual([p.name for p in density.discover_videos(root,output)],['part_2.ts','part_10.ts'])

    def test_real_decoder_batch_tail_and_peak_image(self):
        import cv2
        import numpy as np
        class FakeDetector:
            index=0
            def set_img_area(self,shape):
                pass
            def run_inference_batch(self,frames,use_1280):
                out=[]
                for frame in frames:
                    count=[2,5,1][self.index];self.index+=1
                    out.append((np.array([[10,10,40,40]]*count),np.array([.9]*count),None,None))
                return out,{}
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);video=root/'clip.avi'
            writer=cv2.VideoWriter(str(video),cv2.VideoWriter_fourcc(*'MJPG'),10,(64,48))
            self.assertTrue(writer.isOpened())
            for _ in range(30):writer.write(np.zeros((48,64,3),dtype=np.uint8))
            writer.release()
            args=SimpleNamespace(start_second=.5,duration=2.1,start_time=None,sample_seconds=1,batch_size=2,window_seconds=1)
            result=density.analyze_video(video,FakeDetector(),args,root/'out','clip.avi')
            self.assertEqual(result['sample_count'],3)
            self.assertEqual((result['peak']['frame'],result['peak']['pig_count']),(16,5))
            self.assertTrue((root/'out/peak.jpg').is_file())
            self.assertTrue(result['windows'][0]['partial_window'])
            self.assertTrue(result['windows'][-1]['partial_window'])
            density.write_report(root,{'sample_seconds':1,'window_seconds':1,'top_windows':result['windows'],'videos':[result]})
            page=(root/'report.html').read_text()
            self.assertNotIn('__DATA__',page)
            self.assertIn('application/json',page)


if __name__=='__main__':
    unittest.main()
