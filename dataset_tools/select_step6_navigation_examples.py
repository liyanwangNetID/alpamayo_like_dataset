#!/usr/bin/env python3
"""Select representative Step 6 Navigation keyframes for straight/left/right videos."""
from __future__ import annotations
import argparse,csv,json,re
from collections import defaultdict
from pathlib import Path

def vkey(x): return tuple(int(n) for n in re.findall(r'\d+',str(x or ''))) or (0,)
def load(path):
    with path.open(encoding='utf-8') as f:
        for line in f:
            if line.strip(): yield json.loads(line)
def first(path):
    try: return next(load(path))
    except StopIteration: return {}
def latest(root,patterns,label):
    rows=[]
    for pat in patterns:
        for p in root.glob(pat):
            h=first(p); versions=[h.get(k) for k in ('navigation_format_version','keyframe_format_version','feature_format_version','generator_version','profiler_version')]
            rows.append((max((vkey(x) for x in versions if x),default=(0,)),vkey(p.name),p))
    if not rows: raise SystemExit(f'{label} not found under {root}')
    return max(rows)[2]
def schema_dir(outcome):
    ds=[p for p in (outcome/'annotations').iterdir() if p.is_dir()]
    if not ds: raise SystemExit('No annotation schema directory')
    return max(ds,key=lambda p:(vkey(p.name),p.name))
def normalize_clip(v): return v if v.startswith('test_clip_') else f'test_clip_{int(v):03d}'

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--annotation-root',type=Path,required=True)
    ap.add_argument('--output-root',type=Path,required=True)
    ap.add_argument('--top-k',type=int,default=5)
    a=ap.parse_args(); ann=schema_dir(a.annotation_root.expanduser().resolve()); inter=ann/'intermediate'
    paths={
      'keyframes':latest(ann,['keyframes*.jsonl'],'keyframes'),
      'navigation':latest(ann,['navigation*.jsonl'],'navigation'),
      'branch':latest(inter,['navigation_branch_context_v*.jsonl'],'branch context'),
      'route':latest(inter,['navigation_route_features_v*.jsonl'],'route features'),
    }
    keys=list(load(paths['keyframes'])); nav={x['anchor_id']:x for x in load(paths['navigation'])}; branch={x['anchor_id']:x for x in load(paths['branch'])}; route={x['anchor_id']:x for x in load(paths['route'])}
    key_index=defaultdict(dict)
    byclip=defaultdict(list)
    for x in keys: byclip[x['clip_id']].append(x)
    for clip,items in byclip.items():
        for i,x in enumerate(sorted(items,key=lambda z:z['anchor_ns']),1): key_index[clip][x['anchor_id']]=i
    rows=[]
    for k in keys:
        n=nav.get(k['anchor_id']); b=branch.get(k['anchor_id'],{}); r=route.get(k['anchor_id'],{})
        if not n: continue
        action=n.get('navigation',{}).get('action')
        if action not in {'straight','left','right'}: continue
        bc=b.get('branch_context',{}); rf=r.get('route',{})
        observed=bc.get('observed_branch_count',0) or 0; quality=n.get('navigation',{}).get('quality_status')=='usable'
        route_change=abs(float(rf.get('route_signed_heading_change_rad') or 0))*180/3.141592653589793
        score=(100 if quality else 0)+(35 if observed else 0)+min(route_change,90)*.4
        if action=='straight': score += 25 if observed==0 else 0
        else: score += 20 if observed>0 else 0
        rows.append({'action':action,'score':round(score,2),'clip_id':k['clip_id'],'keyframe_index':key_index[k['clip_id']][k['anchor_id']],
          'anchor_id':k['anchor_id'],'anchor_ns':k['anchor_ns'],'decision_source':n['navigation'].get('decision_source'),'reasons':n['navigation'].get('reasons',[]),
          'observed_branch_count':observed,'route_heading_change_deg':round(route_change,2)})
    selected={}
    for action in ('straight','left','right'):
        cand=sorted((x for x in rows if x['action']==action),key=lambda x:(-x['score'],x['clip_id'],x['anchor_ns']))[:a.top_k]
        selected[action]=cand
    a.output_root.mkdir(parents=True,exist_ok=True)
    report={'tool_version':'step6_example_selector_v01','annotation_schema_directory':str(ann),'resolved_files':{k:str(v) for k,v in paths.items()},'top_candidates':selected,'recommended':{k:(v[0] if v else None) for k,v in selected.items()}}
    (a.output_root/'step6_navigation_example_candidates_v01.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n')
    with (a.output_root/'step6_navigation_example_candidates_v01.csv').open('w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=['action','rank','score','clip_id','keyframe_index','anchor_id','decision_source','observed_branch_count','route_heading_change_deg']); w.writeheader()
        for action,cands in selected.items():
            for rank,x in enumerate(cands,1): w.writerow({**{k:x[k] for k in w.fieldnames if k not in {'rank'}},'rank':rank})
    print('[INFO] Files used:'); [print(f'  {k}: {v}') for k,v in paths.items()]
    print('\nRecommended examples:')
    for action in ('straight','left','right'):
        x=report['recommended'][action]
        print(f"  {action:8s}: {x['clip_id']} keyframe {x['keyframe_index']} score={x['score']}" if x else f'  {action}: none')
    print(f"[OK] {a.output_root/'step6_navigation_example_candidates_v01.json'}")
if __name__=='__main__': main()
