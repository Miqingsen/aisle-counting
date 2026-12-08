from pathlib import Path
import json,csv,statistics,collections
b=Path('/tmp/video_frame_audit');pairs=json.loads((b/'metadata.json').read_text())
packets={(r['group'],r['id'],r['kind']):r for r in json.loads((b/'packets_all.json').read_text())}
rows=[]
for p in pairs:
 row={'group':p['group'],'video_id':p['id']}
 for kind in ('source','output'):
  key=p['group'],p['id'],kind;r=packets[key];dp=b/f'{p["group"]}_{p["id"]}_{kind}_decode.json'
  row[kind+'_packets']=r['packets'];row[kind+'_max_pts_gap_ms']=round(r['max_interval_s']*1000,3);row[kind+'_pts_gaps_over_60ms']=r['gap_over_60ms_count']
  row[kind+'_actual_pts_fps']=round((r['pts_count']-1)/r['pts_span_s'],6)
  if dp.exists():
   d=json.loads(dp.read_text());events=d['freeze_events'];dur=[e['value'] for e in events if e['type']=='freeze_duration']
   if events and events[-1]['type']=='freeze_start':
    dur.append(max(0, r['pts_span_s']+.04-events[-1]['value']))
   row[kind+'_decoded']=d['decoded_frames'];row[kind+'_decode_error_lines']=len(d['decode_error_lines']);row[kind+'_repeat_reduced_frames']=d['adjacent_identical_reduced_frames'];row[kind+'_max_identical_run_frames']=d['max_identical_run_frames'];row[kind+'_low_motion_ge1s']=sum(x>=1 for x in dur);row[kind+'_longest_low_motion_s']=max(dur,default=0);row[kind+'_decode_returncode']=d['returncode']
  else:
   for field in ('decoded','decode_error_lines','repeat_reduced_frames','max_identical_run_frames','low_motion_ge1s','longest_low_motion_s','decode_returncode'):row[kind+'_'+field]='pending'
 row['pipeline_decoded']=p['pipeline'].get('decoded');row['pipeline_infer_completed']=p['pipeline'].get('infer_completed');row['pipeline_record_frames']=p['pipeline'].get('record_frames');row['duration_difference_s']=round(packets[p['group'],p['id'],'output']['pts_span_s']-packets[p['group'],p['id'],'source']['pts_span_s'],3)
 rows.append(row)
(b/'comparison.json').write_text(json.dumps(rows,indent=2))
with (b/'comparison.csv').open('w',newline='') as f:
 w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
for r in rows:
 print(r['group'],r['video_id'],'src',r['source_decoded'],'out',r['output_decoded'],'errors',r['source_decode_error_lines'],r['output_decode_error_lines'],'repeatmax',r['source_max_identical_run_frames'],r['output_max_identical_run_frames'],'motionmax',r['source_longest_low_motion_s'],r['output_longest_low_motion_s'])
print('complete',sum(r['source_decoded']!='pending' for r in rows),sum(r['output_decoded']!='pending' for r in rows))
