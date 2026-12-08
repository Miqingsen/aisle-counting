import subprocess,json,time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
import numpy as np
base=Path('/tmp/video_frame_audit')
pairs=json.loads((base/'metadata.json').read_text())
def scan(task):
 group,vid,kind,path=task
 log=base/f'{group}_{vid}_{kind}_packets.stderr'
 with log.open('w') as err:
  p=subprocess.run(['ffprobe','-v','warning','-select_streams','v:0','-show_packets','-show_entries','packet=pts_time,dts_time,duration_time,flags','-of','json',path],stdout=subprocess.PIPE,stderr=err)
 data=json.loads(p.stdout);packets=data.get('packets',[])
 pts=np.array([float(x['pts_time']) for x in packets if 'pts_time' in x]);ordered=np.sort(pts);delta=np.diff(ordered)
 pos=delta[delta>1e-7];median=float(np.median(pos)) if len(pos) else None
 gaps=[]
 for i in np.flatnonzero(delta>0.06):
  gaps.append({'after_packet_time_s':round(float(ordered[i]-ordered[0]),6),'gap_s':round(float(delta[i]),6),'estimated_missing_at_25fps':max(0,round(float(delta[i])/.04)-1)})
 dts=np.array([float(x['dts_time']) for x in packets if 'dts_time' in x])
 result={'group':group,'id':vid,'kind':kind,'packets':len(packets),'pts_count':len(pts),'pts_span_s':float(ordered[-1]-ordered[0]) if len(pts)>1 else 0,'median_interval_s':median,'min_interval_s':float(delta.min()) if len(delta) else None,'max_interval_s':float(delta.max()) if len(delta) else None,'duplicate_pts':int(np.sum(delta==0)),'dts_backwards':int(np.sum(np.diff(dts)<0)),'gap_over_60ms_count':len(gaps),'gaps':gaps,'stderr_lines':len(log.read_text().splitlines()),'returncode':p.returncode}
 (base/f'{group}_{vid}_{kind}_packets.json').write_text(json.dumps(result,indent=2))
 return result
tasks=[(p['group'],p['id'],k,p[k]) for p in pairs for k in ('source','output')]
results=[]
with ThreadPoolExecutor(max_workers=4) as ex:
 for f in as_completed([ex.submit(scan,t) for t in tasks]):
  r=f.result();results.append(r);print(r['group'],r['id'],r['kind'],'packets',r['packets'],'max_gap',round(r['max_interval_s'],6),'gaps',r['gap_over_60ms_count'],'warnings',r['stderr_lines'],flush=True)
(base/'packets_all.json').write_text(json.dumps(results,indent=2))
