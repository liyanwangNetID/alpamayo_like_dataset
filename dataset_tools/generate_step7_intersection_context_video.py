#!/usr/bin/env python3
"""Generate a Step 7 intersection-context showcase video for one keyframe."""
from __future__ import annotations
import argparse,json,math,re,subprocess,sys,tempfile
from pathlib import Path
from statistics import median
from PIL import Image,ImageDraw,ImageFont

def tools_root():
    for p in [Path(__file__).resolve().parent,Path.cwd(),*Path.cwd().parents,Path('/home/lab/alpamayo_like_dataset/dataset_tools')]:
        if (p/'step2/clip_reader.py').is_file():return p
        if (p/'dataset_tools/step2/clip_reader.py').is_file():return p/'dataset_tools'
    raise RuntimeError('dataset_tools not found')
TOOLS=tools_root();sys.path.insert(0,str(TOOLS))
from step2.clip_reader import CAMERA_NAMES,DEFAULT_CAMERA_TOLERANCE_NS,DrivingClipReader
from step2.temporal_index import synchronize_cameras_at

def load(p):
    with p.open(encoding='utf-8') as f:
        for line in f:
            if line.strip():yield json.loads(line)
def first(p):
    try:return next(load(p))
    except Exception:return {}
def vkey(x):return tuple(int(n) for n in re.findall(r'\d+',str(x or ''))) or (0,)
def discover(root,kind):
    found=[]
    for p in root.rglob('*.jsonl'):
        r=first(p);n=p.name.lower()
        if kind=='key':ok='anchor_id'in r and 'anchor_ns'in r and 'clip_id'in r and ('keyframe'in n or 'events'in r)
        elif kind=='scene':ok=p.name == 'scene_facts.jsonl' and 'road_context' in r
        elif kind=='ego_road':ok=p.name == 'ego_road_features.jsonl' and 'anchor_id' in r and 'track_id' not in r
        else:ok=False
        if ok:found.append((max((vkey(r.get(k)) for k in ('scene_fact_format_version','keyframe_format_version','generator_version','schema_version') if r.get(k)),default=(0,)),str(p),p))
    if not found:raise SystemExit(f'{kind} product not found under {root}')
    return sorted(found, key=lambda item: (Path(item[-1]).name not in {'scene_facts.jsonl','ego_road_features.jsonl','keyframes.jsonl'}, str(item[-1])))[0][-1]
def clipid(v):return v if v.startswith('test_clip_') else f'test_clip_{int(v):03d}'
def font(n,b=False):
    for p in [f"/usr/share/fonts/truetype/dejavu/DejaVuSans{'-Bold' if b else ''}.ttf",f"/usr/share/fonts/truetype/liberation2/LiberationSans{'-Bold' if b else '-Regular'}.ttf"]:
        if Path(p).is_file():return ImageFont.truetype(p,n)
    return ImageFont.load_default()
def pretty(x):return str(x or 'unknown').replace('_',' ').upper()
def fit(im,w=670,h=450):
    im=im.convert('RGB');im.thumbnail((w,h),Image.Resampling.LANCZOS);o=Image.new('RGB',(w,h),'black');o.paste(im,((w-im.width)//2,(h-im.height)//2));return o
def sync(reader,anchor,before,after,tol):
    out=[];used={n:set() for n in CAMERA_NAMES}
    for t in reader.camera_indexes['front_wide'].timestamps_ns:
        if t<anchor-before or t>anchor+after:continue
        g=synchronize_cameras_at(reader.camera_indexes,t,tolerance_ns=tol,prefer_exact=True)
        if g is None or any(g.matches[n].index in used[n] for n in CAMERA_NAMES):continue
        for n in CAMERA_NAMES:used[n].add(g.matches[n].index)
        out.append(g)
    return out
def local(x,y,a):
    dx=x-a.pose.x;dy=y-a.pose.y;c=math.cos(a.pose.yaw);s=math.sin(a.pose.yaw);return c*dx+s*dy,-s*dx+c*dy
def pts(obj):return [(float(p['x']),float(p['y'])) for p in obj.get('points',[]) if isinstance(p,dict) and 'x'in p and 'y'in p]
def local_poly(obj,a):return [local(x,y,a) for x,y in pts(obj)]
def map_data(reader,a,radius=100):
    vm=reader.get_vector_map();lanes=[];wait=[];edges=[]
    for lane in vm.get('lanes',[]):
        c=local_poly(lane.get('centerline',{}),a)
        if c and min(math.hypot(x,y) for x,y in c)<=radius:
            lanes.append({'id':str(lane.get('id','')),'center':c,'left':local_poly(lane.get('left_boundary',{}),a),'right':local_poly(lane.get('right_boundary',{}),a),'successor_ids':[str(x) for x in lane.get('successor_ids',[])]})
    for item in vm.get('wait_lines',[]):
        poly=local_poly(item.get('polyline',{}),a)
        if poly and min(math.hypot(x,y) for x,y in poly)<=radius:wait.append({'id':str(item.get('id','')),'type':item.get('wait_line_type'),'poly':poly})
    for item in vm.get('road_edges',[]):
        poly=local_poly(item.get('polyline',item),a)
        if poly and min(math.hypot(x,y) for x,y in poly)<=radius:edges.append(poly)
    return vm,lanes,wait,edges
def ego_track(reader,groups,anchor_state):
    out=[]
    for g in groups:
        st=reader.get_ego_state_at(g.target_ns)
        if st is not None:
            x,y=local(st.pose.x,st.pose.y,anchor_state);out.append({'ns':g.target_ns,'x':x,'y':y,'yaw':st.pose.yaw-anchor_state.pose.yaw,'speed':st.speed})
    return out
def nearest(rows,ns):return min(rows,key=lambda r:abs(r['ns']-ns))
def esc(p):return str(p).replace("'","'\\''")
def ffconcat(paths,stamps,path,holdidx,hold):
    ds=[max(.02,min(.5,(b-a)/1e9)) for a,b in zip(stamps,stamps[1:])];ds.append(median(ds) if ds else .1);lines=['ffconcat version 1.0']
    for i,(p,dur) in enumerate(zip(paths,ds)):lines += [f"file '{esc(p)}'",f'duration {dur+(hold if i==holdidx else 0):.9f}']
    lines.append(f"file '{esc(paths[-1])}'");path.write_text('\n'.join(lines)+'\n')
W,H,PX,TY=1920,1080,1340,900
C={'bg':'#0b1220','panel':'#111b2e','text':'#f7fafc','muted':'#aebbd0','line':'#34445f','blue':'#3b82f6','cyan':'#22d3ee','yellow':'#facc15','green':'#22c55e','red':'#fb7185'}
LAY=(('front_wide',0,0),('front_tele',670,0),('cross_left',0,450),('cross_right',670,450))
def number(obj,*names):
    for n in names:
        v=obj.get(n)
        if isinstance(v,(int,float)) and not isinstance(v,bool):return float(v)
    return None
def render(g,cid,ki,kn,scene,road,lanes,wait,edges,track,anchor_ns,map_id):
    im=Image.new('RGB',(W,H),C['bg']);d=ImageDraw.Draw(im);rel=(g.target_ns-anchor_ns)/1e9;at_anchor=abs(rel)<.16
    for name,x,y in LAY:
        with Image.open(g.matches[name].value.image_path) as src:pane=fit(src)
        im.paste(pane,(x,y));d.rectangle((x,y,x+670,y+34),fill='black');d.text((x+12,y+5),pretty(name),font=font(18,True),fill='white')
    d.rectangle((PX,0,W,TY),fill=C['panel']);rc=scene.get('road_context',{});kind=rc.get('type');prox=rc.get('intersection_proximity');wait_dist=number(road,'nearest_wait_line_distance_m','wait_line_distance_m')
    evidence=road.get('intersection_evidence') or rc.get('intersection_evidence') or [];ev_count=len(evidence) if isinstance(evidence,list) else int(bool(evidence))
    d.text((PX+25,20),'STEP 7 · INTERSECTION CONTEXT',font=font(20,True),fill=C['muted']);d.text((PX+25,52),f'{cid}  ·  KEYFRAME {ki}/{kn}',font=font(24,True),fill=C['text'])
    d.rounded_rectangle((PX+25,94,W-25,174),radius=10,fill='#172554');d.text((PX+42,108),f'ROAD  {pretty(kind)}',font=font(21,True),fill='white');d.text((PX+42,142),f'Proximity: {pretty(prox)}   Quality: {pretty(rc.get("quality_status") or scene.get("quality",{}).get("status"))}',font=font(13),fill='#cbd5e1');curve=rc.get('road_curvature',{});d.text((PX+310,108),f"CURVATURE {pretty(curve.get('type'))}",font=font(15,True),fill=C['cyan'])
    bx0,by0,bx1,by1=PX+25,195,W-25,665;d.rounded_rectangle((bx0,by0,bx1,by1),radius=12,fill='#08111f',outline=C['line'],width=2);d.text((bx0+12,by0+10),'REAL VECTOR MAP · ANCHOR EGO FRAME',font=font(14,True),fill=C['text'])
    allp=[p for lane in lanes for p in lane['center'] if -25<=p[0]<=100 and -50<=p[1]<=50]+[p for w in wait for p in w['poly']]+[(r['x'],r['y']) for r in track]
    if not allp:allp=[(-10,-25),(70,25)]
    xs=[p[0] for p in allp];ys=[p[1] for p in allp];xmin=min(min(xs),-12);xmax=max(max(xs),50);ymin=min(min(ys),-25);ymax=max(max(ys),25);pad=5;xmin-=pad;xmax+=pad;ymin-=pad;ymax+=pad
    iw,ih=bx1-bx0-24,by1-by0-45;scale=min(iw/max(ymax-ymin,1),ih/max(xmax-xmin,1));cx=bx0+12+iw/2-scale*(ymin+ymax)/2;cy=by1-10+scale*xmin;sp=lambda p:(cx-scale*p[1],cy-scale*p[0])
    for edge in edges:
        visible=[p for p in edge if xmin-5<=p[0]<=xmax+5 and ymin-5<=p[1]<=ymax+5]
        if len(visible)>1:d.line([sp(p) for p in visible],fill='#334155',width=2)
    for lane in lanes:
        for poly in (lane['left'],lane['right']):
            visible=[p for p in poly if xmin-5<=p[0]<=xmax+5 and ymin-5<=p[1]<=ymax+5]
            if len(visible)>1:d.line([sp(p) for p in visible],fill='#475569',width=2)
        visible=[p for p in lane['center'] if xmin-5<=p[0]<=xmax+5 and ymin-5<=p[1]<=ymax+5]
        if len(visible)>1:d.line([sp(p) for p in visible],fill='#64748b',width=2)
    for w in wait:
        if len(w['poly'])>1:d.line([sp(p) for p in w['poly']],fill=C['red'],width=6)
    current=nearest(track,g.target_ns);past=[(r['x'],r['y']) for r in track if r['ns']<=g.target_ns]
    if len(past)>1:d.line([sp(p) for p in past],fill=C['cyan'],width=4)
    ex,ey=sp((current['x'],current['y']));ang=current['yaw'];front=(ex-scale*2*math.sin(ang),ey-scale*2*math.cos(ang));left=(ex-scale*.8*math.cos(ang),ey+scale*.8*math.sin(ang));right=(ex+scale*.8*math.cos(ang),ey-scale*.8*math.sin(ang));d.polygon([front,left,right],fill='white',outline=C['yellow'])
    d.text((PX+25,685),f'WAIT LINE DISTANCE  {wait_dist:.1f} m' if wait_dist is not None else 'WAIT LINE DISTANCE  NOT AVAILABLE',font=font(17,True),fill=C['red'] if wait_dist is not None else C['muted'])
    d.text((PX+25,720),f'INTERSECTION EVIDENCE  {ev_count} item(s)',font=font(16,True),fill=C['text']);d.text((PX+25,752),f'EGO SPEED  {current["speed"]:.1f} m/s',font=font(15),fill=C['text']);d.text((PX+25,783),f'MAP  {map_id[:28]}',font=font(12),fill=C['muted']);d.text((PX+25,812),'Gray: lanes and road edges   Red: wait line   Cyan: observed Ego path',font=font(12),fill=C['muted'])
    d.rectangle((0,TY,W,H),fill='#08101d');d.text((28,930),f'TIME FROM KEYFRAME  {rel:+.2f} s',font=font(25,True),fill=C['yellow'] if at_anchor else C['text']);d.text((28,982),'Formal road context and intersection evidence are shown for the highlighted keyframe.',font=font(18),fill=C['muted'])
    if at_anchor:d.rectangle((PX,0,W,TY),outline=C['yellow'],width=7)
    return im
def main():
    ap=argparse.ArgumentParser();ap.add_argument('--clip',required=True);ap.add_argument('--keyframe-index',type=int,required=True);ap.add_argument('--raw-data-root',type=Path,required=True);ap.add_argument('--annotation-root',type=Path,required=True);ap.add_argument('--output-root',type=Path,required=True);ap.add_argument('--before-seconds',type=float,default=2);ap.add_argument('--after-seconds',type=float,default=5);ap.add_argument('--anchor-hold-seconds',type=float,default=2);ap.add_argument('--output-fps',type=int,default=30);ap.add_argument('--tolerance-ms',type=float,default=DEFAULT_CAMERA_TOLERANCE_NS/1e6);a=ap.parse_args()
    cid=clipid(a.clip);root=a.annotation_root.resolve()/'annotations';kp=discover(root,'key');sp=discover(root,'scene');ep=discover(root,'ego_road');keys=sorted((r for r in load(kp) if r.get('clip_id')==cid),key=lambda r:r['anchor_ns'])
    if not 1<=a.keyframe_index<=len(keys):raise SystemExit(f'{cid} has {len(keys)} keyframes; requested {a.keyframe_index}')
    key=keys[a.keyframe_index-1];scene=next((r for r in load(sp) if r.get('anchor_id')==key['anchor_id']),None);road=next((r for r in load(ep) if r.get('anchor_id')==key['anchor_id']),{})
    if not scene:raise SystemExit('Scene Facts record not found')
    reader=DrivingClipReader(a.raw_data_root.resolve()/cid);groups=sync(reader,key['anchor_ns'],round(a.before_seconds*1e9),round(a.after_seconds*1e9),round(a.tolerance_ms*1e6))
    if not groups:raise SystemExit('No synchronized camera frames')
    anchor_state=reader.get_ego_state_at(key['anchor_ns'])
    if anchor_state is None:raise SystemExit('No Ego state at keyframe')
    vm,lanes,wait,edges=map_data(reader,anchor_state);track=ego_track(reader,groups,anchor_state)
    if not track:raise SystemExit('No Ego trajectory samples')
    outdir=a.output_root.resolve()/cid/f'keyframe_{a.keyframe_index:03d}';outdir.mkdir(parents=True,exist_ok=True);out=outdir/'step7_intersection_context_showcase.mp4'
    with tempfile.TemporaryDirectory(dir=outdir) as td:
        td=Path(td);frames=[]
        for i,g in enumerate(groups):
            p=td/f'f_{i:06d}.jpg';render(g,cid,a.keyframe_index,len(keys),scene,road,lanes,wait,edges,track,key['anchor_ns'],str(vm.get('map_id',''))).save(p,quality=94,subsampling=0);frames.append(p)
        cf=td/'f.ffconcat';near=min(range(len(groups)),key=lambda i:abs(groups[i].target_ns-key['anchor_ns']));ffconcat(frames,[g.target_ns for g in groups],cf,near,a.anchor_hold_seconds);subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y','-f','concat','-safe','0','-i',str(cf),'-vf',f'fps={a.output_fps}','-c:v','libx264','-crf','18','-pix_fmt','yuv420p','-movflags','+faststart',str(out)],check=True)
    report={'clip_id':cid,'keyframe_index':a.keyframe_index,'anchor_id':key['anchor_id'],'scene_facts':scene,'ego_road_features':road,'map_id':vm.get('map_id'),'lane_count_rendered':len(lanes),'wait_line_count_rendered':len(wait),'resolved_files':{'keyframes':str(kp),'scene_facts':str(sp),'ego_road_features':str(ep)},'video':str(out)};(outdir/'step7_intersection_context_showcase_report.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n');print(f'[OK] {cid} keyframe {a.keyframe_index}/{len(keys)} -> {out}')
if __name__=='__main__':raise SystemExit(main())
