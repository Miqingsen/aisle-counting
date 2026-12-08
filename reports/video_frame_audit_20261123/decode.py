from pathlib import Path
import subprocess,json,time,re
from concurrent.futures import ThreadPoolExecutor,as_completed
base=Path('/tmp/video_frame_audit');pairs=json.loads((base/'metadata.json').read_text())
def scan(t):
 group,vid,kind,path=t;stem=f'{group}_{vid}_{kind}';log=base/(stem+'_decode.log');hashes=base/(stem+'.framemd5');start=time.monotonic()
 cmd=['ffmpeg','-nostdin','-hide_banner','-nostats','-loglevel','info','-threads','2','-filter_threads','1','-i',path,'-map','0:v:0','-an','-sn','-dn','-vf','scale=320:180:flags=area,format=gray,crop=320:144:0:18,freezedetect=n=0.001:d=0.2','-vsync','0','-enc_time_base','-1','-f','framemd5','-y',str(hashes)]
 with log.open('w') as err:r=subprocess.run(cmd,stdout=subprocess.DEVNULL,stderr=err)
 frames=0;previous=None;run=0;max_run=0;repeats=0;repeat_runs=[];run_start=None
 with hashes.open() as f:
  for line in f:
   if line.startswith('#') or not line.strip():continue
   fields=line.strip().split(',');h=fields[-1].strip();frames+=1
   if h==previous:
    repeats+=1;run+=1
    if run_start is None:run_start=frames-1
   else:
    if run>=4:repeat_runs.append({'first_frame':run_start,'repeated_frames':run,'nominal_duration_s':round((run+1)/25,3)})
    max_run=max(max_run,run);run=0;run_start=None
   previous=h
 max_run=max(max_run,run)
 if run>=4:repeat_runs.append({'first_frame':run_start,'repeated_frames':run,'nominal_duration_s':round((run+1)/25,3)})
 content=log.read_text(errors='replace');freeze=[]
 for line in content.splitlines():
  match=re.search(r'lavfi\.freezedetect\.(freeze_start|freeze_duration|freeze_end): ([\d.e+-]+)',line)
  if match:freeze.append({'type':match[1],'value':float(match[2])})
 errors=[line for line in content.splitlines() if re.search(r'error|invalid|corrupt|missing|could not|failed|non.monoton|conceal|reference|PPS|NAL unit|out of order',line,re.I)]
 result={'group':group,'id':vid,'kind':kind,'returncode':r.returncode,'decoded_frames':frames,'elapsed_s':round(time.monotonic()-start,2),'adjacent_identical_reduced_frames':repeats,'max_identical_run_frames':max_run+1 if frames else 0,'identical_runs_at_least_5frames':repeat_runs,'freeze_events':freeze,'decode_error_lines':errors,'filter':'scale 320x180 grayscale; crop y=18..161; freezedetect noise=.001 duration=.2s; exact hashes are reduced images, not full pixels'}
 (base/(stem+'_decode.json')).write_text(json.dumps(result,indent=2));return result
jobs=[(p['group'],p['id'],k,p[k]) for p in pairs for k in ('source','output')]
results=[]
with ThreadPoolExecutor(max_workers=6) as ex:
 for f in as_completed([ex.submit(scan,t) for t in jobs]):
  r=f.result();results.append(r);print(r['group'],r['id'],r['kind'],'frames',r['decoded_frames'],'errors',len(r['decode_error_lines']),'repeat',r['adjacent_identical_reduced_frames'],'freezes',len(r['freeze_events']),'elapsed',r['elapsed_s'],flush=True)
(base/'decode_all.json').write_text(json.dumps(results,indent=2))
