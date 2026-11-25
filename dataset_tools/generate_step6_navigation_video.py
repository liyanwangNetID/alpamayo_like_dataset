#!/usr/bin/env python3
"""Generate a Step 6 showcase video with real vector-map topology and Ego trajectory."""
from __future__ import annotations
import argparse,json,math,re,subprocess,sys,tempfile
from statistics import median
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont

def tools_root():
    for p in [Path(__file__).resolve().parent,Path.cwd(),*Path.cwd().parents,Path('/home/lab/alpamayo_like_dataset/dataset_tools')]:
        if (p/'step2/clip_reader.py').is_file(): return p
        if (p/'dataset_tools/step2/clip_reader.py').is_file(): return p/'dataset_tools'
    raise RuntimeError('dataset_tools not found')
TOOLS=tools_root(); sys.path.insert(0,str(TOOLS))
from step2.clip_reader import CAMERA_NAMES,DEFAULT_CAMERA_TOLERANCE_NS,DrivingClipReader
from step2.temporal_index import synchronize_cameras_at

def vkey(x): return tuple(int(n) for n in re.findall(r'\d+',str(x or ''))) or (0,)
def load(p):
    with p.open(encoding='utf-8') as f:
        for line in f:
            if line.strip(): yield json.loads(line)
def first(p):
    try:return next(load(p))
    except StopIteration:return {}
def latest(root,pats,label):
    rows=[]
    for pat in pats:
        for p in root.glob(pat):
            h=first(p); rows.append((max((vkey(h.get(k)) for k in ('navigation_format_version','keyframe_format_version','feature_format_version','generator_version','profiler_version') if h.get(k)),default=(0,)),vkey(p.name),p))
    if not rows: raise SystemExit(f'{label} not found under {root}')
    return max(rows)[2]
def discover_product(root, kind):
    candidates=[]
    for path in root.rglob('*.jsonl'):
        try:
            row=first(path)
        except (OSError,UnicodeDecodeError,json.JSONDecodeError):
            continue
        if not row:
            continue
        if kind=='keyframes':
            matched=('anchor_id' in row and 'anchor_ns' in row and 'clip_id' in row and ('keyframe_format_version' in row or 'selection' in row or 'events' in row or 'keyframe' in path.name.lower()))
            versions=('keyframe_format_version','selector_version','generator_version')
            name_bonus=2 if 'keyframe' in path.name.lower() else 0
        elif kind=='navigation':
            matched=('anchor_id' in row and isinstance(row.get('navigation'),dict) and 'action' in row['navigation'])
            versions=('navigation_format_version','generator_version')
            name_bonus=2 if 'navigation' in path.name.lower() else 0
        else:
            raise ValueError(kind)
        if matched:
            score=max((vkey(row.get(k)) for k in versions if row.get(k)),default=(0,))
            candidates.append((score,name_bonus,vkey(path.name),str(path),path))
    if not candidates:
        raise SystemExit(f'{kind} JSONL not found recursively under {root}')
    return max(candidates)[-1]

def schema(outcome): return max((p for p in (outcome/'annotations').iterdir() if p.is_dir()),key=lambda p:(vkey(p.name),p.name))
def clipid(v): return v if v.startswith('test_clip_') else f'test_clip_{int(v):03d}'
def font(n,b=False):
    for p in [f"/usr/share/fonts/truetype/dejavu/DejaVuSans{'-Bold' if b else ''}.ttf",f"/usr/share/fonts/truetype/liberation2/LiberationSans{'-Bold' if b else '-Regular'}.ttf"]:
        if Path(p).is_file(): return ImageFont.truetype(p,n)
    return ImageFont.load_default()
def fit(im,w=670,h=450):
    im=im.convert('RGB'); im.thumbnail((w,h),Image.Resampling.LANCZOS); out=Image.new('RGB',(w,h),'black'); out.paste(im,((w-im.width)//2,(h-im.height)//2)); return out
def pretty(x): return str(x or 'unknown').replace('_',' ').upper()

def sync(reader,anchor,before,after,tol):
    out=[]; used={n:set() for n in CAMERA_NAMES}
    for t in reader.camera_indexes['front_wide'].timestamps_ns:
        if t < anchor-before: continue
        if after is not None and t > anchor+after: continue
        g=synchronize_cameras_at(reader.camera_indexes,t,tolerance_ns=tol,prefer_exact=True)
        if g is None or any(g.matches[n].index in used[n] for n in CAMERA_NAMES): continue
        for n in CAMERA_NAMES: used[n].add(g.matches[n].index)
        out.append(g)
    return out

def local_xy(x,y,a):
    dx=x-a.pose.x; dy=y-a.pose.y; c=math.cos(a.pose.yaw); s=math.sin(a.pose.yaw)
    return (c*dx+s*dy,-s*dx+c*dy)  # forward, left

def ego_series(reader,groups,anchor):
    valid=[]
    for g in groups:
        st=reader.get_ego_state_at(g.target_ns)
        if st is not None and getattr(st,'pose',None) is not None: valid.append((g.target_ns,st))
    if not valid:return [],None
    a=reader.get_ego_state_at(anchor)
    if a is None or getattr(a,'pose',None) is None: _,a=min(valid,key=lambda q:abs(q[0]-anchor))
    rows=[]
    for ns,st in valid:
        x,y=local_xy(st.pose.x,st.pose.y,a)
        rows.append({'ns':ns,'t':(ns-anchor)/1e9,'x':x,'y':y,'yaw':math.atan2(math.sin(st.pose.yaw-a.pose.yaw),math.cos(st.pose.yaw-a.pose.yaw)),'speed':st.speed})
    return rows,a

def nearest(series,ns): return min(series,key=lambda r:abs(r['ns']-ns))
def points(raw):
    if not isinstance(raw,dict): return []
    return [(float(p['x']),float(p['y'])) for p in raw.get('points',[]) if isinstance(p,dict) and 'x' in p and 'y' in p]
def map_local(poly,a): return [local_xy(x,y,a) for x,y in poly]

def topology(reader,a,radius=95.0):
    vm=reader.get_vector_map(); lanes=[]
    for lane in vm.get('lanes',[]):
        center=map_local(points(lane.get('centerline')),a)
        if not center or min(math.hypot(x,y) for x,y in center)>radius: continue
        lanes.append({'id':str(lane.get('id','')),'center':center,'left':map_local(points(lane.get('left_boundary')),a),'right':map_local(points(lane.get('right_boundary')),a)})
    return lanes,vm

def route_local(reader,anchor):
    timed=reader.get_navigation_route_at(anchor)
    if timed is None:return []
    return [(float(p['position']['x']),float(p['position']['y'])) for p in timed.message.get('points',[]) if p.get('valid') and isinstance(p.get('position'),dict)]

def bounds(lanes,route,series):
    focus=list(route)+[(r['x'],r['y']) for r in series]
    if not focus: focus=[(0,0),(40,0)]
    # Include nearby real lane geometry, but prevent distant map contents shrinking the intersection.
    for lane in lanes:
        if any(math.hypot(x,y)<=85 for x,y in lane['center']): focus.extend((x,y) for x,y in lane['center'] if math.hypot(x,y)<=100)
    xs=[p[0] for p in focus]; ys=[p[1] for p in focus]
    xmin,xmax=min(xs),max(xs); ymin,ymax=min(ys),max(ys)
    xmin=min(xmin,-8); xmax=max(xmax,38); ymin=min(ymin,-18); ymax=max(ymax,18)
    pad=max(6,0.10*max(xmax-xmin,ymax-ymin)); return xmin-pad,xmax+pad,ymin-pad,ymax+pad

W,H,PX,TY=1920,1080,1340,900
C={'bg':'#0b1220','panel':'#111b2e','text':'#f7fafc','muted':'#aebbd0','line':'#34445f','blue':'#3b82f6','cyan':'#22d3ee','yellow':'#facc15','green':'#22c55e','gray':'#52627b'}
LAY=(('front_wide',0,0),('front_tele',670,0),('cross_left',0,450),('cross_right',670,450))

def render(g,clip,index,total,nav,series,lanes,route,bbox,map_id,anchor_ns):
    im=Image.new('RGB',(W,H),C['bg']); d=ImageDraw.Draw(im)
    for name,x,y in LAY:
        with Image.open(g.matches[name].value.image_path) as src:pane=fit(src)
        im.paste(pane,(x,y)); d.rectangle((x,y,x+670,y+34),fill='black'); d.text((x+12,y+5),pretty(name),font=font(18,True),fill='white')
    d.rectangle((PX,0,W,TY),fill=C['panel']); action=nav['navigation']['action']
    d.text((PX+28,20),'STEP 6 · REAL MAP NAVIGATION',font=font(20,True),fill=C['muted']); d.text((PX+28,52),clip,font=font(25,True),fill=C['text']); d.text((PX+28,87),f'KEYFRAME {index} / {total}',font=font(16,True),fill=C['muted'])
    d.rounded_rectangle((PX+28,118,W-28,174),radius=10,fill=C['blue']); d.text((PX+46,131),f'SELECTED ROUTE  {pretty(action)}',font=font(22,True),fill='white')
    text=nav['navigation'].get('text') or ''; d.text((PX+28,188),str(text),font=font(15),fill=C['text'])
    bx0,by0,bx1,by1=PX+28,225,W-28,760; d.rounded_rectangle((bx0,by0,bx1,by1),radius=14,fill='#08111f',outline=C['line'],width=2)
    d.text((bx0+14,by0+10),'LOCAL VECTOR MAP · ANCHOR FRAME',font=font(15,True),fill=C['text'])
    xmin,xmax,ymin,ymax=bbox; iw,ih=(bx1-bx0-30),(by1-by0-55); scale=min(iw/max(ymax-ymin,1),ih/max(xmax-xmin,1))
    cx=bx0+15+iw/2-scale*(ymin+ymax)/2; cy=by1-15+scale*xmin
    def sp(p): return (cx-scale*p[1],cy-scale*p[0])
    for lane in lanes:
        for edge in (lane['left'],lane['right']):
            if len(edge)>1:d.line([sp(p) for p in edge],fill='#334155',width=2)
        if len(lane['center'])>1:d.line([sp(p) for p in lane['center']],fill='#64748b',width=2)
    if len(route)>1:d.line([sp(p) for p in route],fill=C['blue'],width=7,joint='curve')
    current=nearest(series,g.target_ns); past=[(r['x'],r['y']) for r in series if r['ns']<=g.target_ns]
    future=[(r['x'],r['y']) for r in series if r['ns']>g.target_ns]
    if len(future)>1:d.line([sp(p) for p in future],fill='#164e63',width=3)
    if len(past)>1:d.line([sp(p) for p in past],fill=C['cyan'],width=5,joint='curve')
    ax,ay=sp((0,0)); d.ellipse((ax-8,ay-8,ax+8,ay+8),outline=C['yellow'],width=3)
    ex,ey=sp((current['x'],current['y'])); ang=current['yaw']; f=(ex-scale*2.2*math.sin(ang),ey-scale*2.2*math.cos(ang)); l=(ex-scale*.9*math.cos(ang),ey-scale*.9*math.sin(ang)); r=(ex+scale*.9*math.cos(ang),ey-scale*.9*math.sin(ang)); d.polygon([f,l,r],fill='white',outline=C['yellow'])
    d.text((PX+28,780),f"Ego: forward {current['x']:+.1f} m · left {current['y']:+.1f} m",font=font(15,True),fill=C['text'])
    d.text((PX+28,808),f"Speed: {current['speed']:.1f} m/s · relative yaw {math.degrees(current['yaw']):+.1f}°",font=font(14),fill=C['muted'])
    d.text((PX+28,834),f"Map lanes shown: {len(lanes)} · Map: {map_id[:18]}",font=font(13),fill=C['muted'])
    d.rectangle((0,TY,W,H),fill='#08101d'); rel=(g.target_ns-anchor_ns)/1e9; d.text((28,930),f'TIME FROM KEYFRAME  {rel:+.2f} s',font=font(25,True),fill=C['yellow'] if abs(rel)<.12 else C['text'])
    d.text((28,982),'Gray: real lane geometry   Blue: recorded navigation route   Cyan: observed Ego trajectory   Yellow ring: keyframe',font=font(18),fill=C['muted'])
    if abs(rel)<.12:d.rectangle((PX,0,W,TY),outline=C['yellow'],width=7)
    return im

def esc(p):return str(p).replace("'","'\\''")
def ffconcat(paths,stamps,path,holdidx,hold):
    ds=[max(.02,min(.5,(b-a)/1e9)) for a,b in zip(stamps,stamps[1:])]; ds.append(median(ds) if ds else .1); lines=['ffconcat version 1.0']
    for i,(p,dur) in enumerate(zip(paths,ds)):
        lines+= [f"file '{esc(p)}'",f'duration {dur+(hold if i==holdidx else 0):.9f}']
    lines.append(f"file '{esc(paths[-1])}'"); path.write_text('\n'.join(lines)+'\n')

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--clip',required=True); ap.add_argument('--keyframe-index',type=int,required=True); ap.add_argument('--raw-data-root',type=Path,required=True); ap.add_argument('--annotation-root',type=Path,required=True); ap.add_argument('--output-root',type=Path,required=True); ap.add_argument('--before-seconds',type=float,default=2); ap.add_argument('--after-seconds',type=float,default=None,help='Default: play to clip end'); ap.add_argument('--anchor-hold-seconds',type=float,default=2); ap.add_argument('--output-fps',type=int,default=30); ap.add_argument('--tolerance-ms',type=float,default=DEFAULT_CAMERA_TOLERANCE_NS/1e6); a=ap.parse_args()
    clip=clipid(a.clip); ann=a.annotation_root.resolve()/'annotations'; keyp=discover_product(ann,'keyframes'); navp=discover_product(ann,'navigation'); print(f'[INFO] keyframes: {keyp}'); print(f'[INFO] navigation: {navp}')
    keys=sorted((x for x in load(keyp) if x['clip_id']==clip),key=lambda x:x['anchor_ns']); n=len(keys)
    if a.keyframe_index<1 or a.keyframe_index>n: print(f'[SKIP] {clip} has {n} keyframes; requested {a.keyframe_index}. No video generated.'); return 0
    key=keys[a.keyframe_index-1]; nav=next((x for x in load(navp) if x['anchor_id']==key['anchor_id']),None)
    if not nav:raise SystemExit('Navigation record not found')
    clip_root=a.raw_data_root.resolve()/clip
    map_path=clip_root/'map'/'vector_map.json'
    if not map_path.is_file():
        raise SystemExit(f'Real vector map missing for {clip}: {map_path}')
    reader=DrivingClipReader(clip_root)
    groups=sync(reader,key['anchor_ns'],round(a.before_seconds*1e9),None if a.after_seconds is None else round(a.after_seconds*1e9),round(a.tolerance_ms*1e6))
    if not groups:raise SystemExit('No synchronized camera frames available')
    series,anchor_state=ego_series(reader,groups,key['anchor_ns'])
    if not series or anchor_state is None:raise SystemExit('No valid Ego-state samples available')
    lanes,vm=topology(reader,anchor_state)
    route=route_local(reader,key['anchor_ns'])
    if not lanes:
        raise SystemExit(f'No real lane geometry near the keyframe for {clip}')
    if len(route)<2:
        raise SystemExit(f'No valid recorded navigation route at the keyframe for {clip}')
    bbox=bounds(lanes,route,series)
    print(f'[INFO] clip map: {map_path}')
    print(f"[INFO] map_id: {vm.get('map_id','')} | total lanes: {len(vm.get('lanes',[]))} | rendered lanes: {len(lanes)} | route points: {len(route)}")
    outdir=a.output_root.resolve()/clip/f'keyframe_{a.keyframe_index:03d}'; outdir.mkdir(parents=True,exist_ok=True); out=outdir/'step6_navigation_showcase_real_map.mp4'
    with tempfile.TemporaryDirectory(dir=outdir) as td:
        td=Path(td); frames=[]
        for i,g in enumerate(groups):
            p=td/f'f_{i:06d}.jpg'; render(g,clip,a.keyframe_index,n,nav,series,lanes,route,bbox,str(vm.get('map_id','')),key['anchor_ns']).save(p,quality=94,subsampling=0); frames.append(p)
        cf=td/'f.ffconcat'; near=min(range(len(groups)),key=lambda i:abs(groups[i].target_ns-key['anchor_ns'])); ffconcat(frames,[g.target_ns for g in groups],cf,near,a.anchor_hold_seconds)
        subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y','-f','concat','-safe','0','-i',str(cf),'-vf',f'fps={a.output_fps}','-c:v','libx264','-crf','18','-pix_fmt','yuv420p','-movflags','+faststart',str(out)],check=True)
    report={'tool_version':'step6_navigation_showcase_v09_real_map_all_clips','clip_id':clip,'keyframe_index':a.keyframe_index,'navigation':nav,'map_file':str(map_path),'map_id':vm.get('map_id'),'map_lane_count_total':len(vm.get('lanes',[])),'map_lane_count_rendered':len(lanes),'route_point_count':len(route),'ego_sample_count':len(series),'local_bounds':bbox,'resolved_files':{'keyframes':str(keyp),'navigation':str(navp)},'video':str(out)}
    (outdir/'step6_navigation_showcase_real_map_report.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n'); print(f"[OK] {clip} keyframe {a.keyframe_index}/{n}: real-map {nav['navigation']['action']} -> {out}")
if __name__=='__main__':raise SystemExit(main())
