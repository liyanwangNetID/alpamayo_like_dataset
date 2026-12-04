#!/usr/bin/env python3
"""Render a complete Step 7 clip with Road Context changes at all keyframes."""
from __future__ import annotations
import argparse,json,math,re,subprocess,sys,tempfile
from pathlib import Path
from statistics import median
from PIL import Image,ImageDraw,ImageFont

def root():
    for p in [Path(__file__).resolve().parent,Path.cwd(),*Path.cwd().parents,Path('/home/lab/alpamayo_like_dataset/dataset_tools')]:
        q=p if (p/'step2/clip_reader.py').is_file() else p/'dataset_tools'
        if (q/'step2/clip_reader.py').is_file():return q
    raise RuntimeError('dataset_tools not found')
TOOLS=root();sys.path.insert(0,str(TOOLS))
from step2.clip_reader import CAMERA_NAMES,DEFAULT_CAMERA_TOLERANCE_NS,DrivingClipReader
from step2.temporal_index import synchronize_cameras_at

def load(p):
    with p.open(encoding='utf-8') as f:
        for line in f:
            if line.strip():yield json.loads(line)
def first(p):
    try:return next(load(p))
    except Exception:return {}
def vk(x):return tuple(int(n) for n in re.findall(r'\d+',str(x or ''))) or (0,)
def discover(r,kind):
    out=[]
    for p in r.rglob('*.jsonl'):
        x=first(p);n=p.name.lower()
        ok=('anchor_id'in x and 'anchor_ns'in x and 'clip_id'in x and ('keyframe' in n or 'events' in x)) if kind=='key' else (p.name == 'scene_facts.jsonl' and 'road_context' in x)
        if ok:out.append((max((vk(x.get(k)) for k in ('scene_fact_format_version','keyframe_format_version','generator_version') if x.get(k)),default=(0,)),str(p),p))
    if not out:raise SystemExit(f'{kind} product not found')
    return sorted(out, key=lambda item: (Path(item[-1]).name != 'scene_facts.jsonl', str(item[-1])))[0][-1]
def cid(v):return v if v.startswith('test_clip_') else f'test_clip_{int(v):03d}'
def font(n,b=False):
    p=f"/usr/share/fonts/truetype/dejavu/DejaVuSans{'-Bold' if b else ''}.ttf";return ImageFont.truetype(p,n) if Path(p).is_file() else ImageFont.load_default()
def fit(im,w=670,h=450):
    im=im.convert('RGB');im.thumbnail((w,h),Image.Resampling.LANCZOS);o=Image.new('RGB',(w,h),'black');o.paste(im,((w-im.width)//2,(h-im.height)//2));return o
def pretty(x):return str(x or 'unknown').replace('_',' ').upper()
def sync(reader,tol):
    out=[];used={n:set() for n in CAMERA_NAMES}
    for t in reader.camera_indexes['front_wide'].timestamps_ns:
        g=synchronize_cameras_at(reader.camera_indexes,t,tolerance_ns=tol,prefer_exact=True)
        if g is None or any(g.matches[n].index in used[n] for n in CAMERA_NAMES):continue
        for n in CAMERA_NAMES:used[n].add(g.matches[n].index)
        out.append(g)
    return out
def local(x,y,a):
    dx=x-a.pose.x;dy=y-a.pose.y;c=math.cos(a.pose.yaw);s=math.sin(a.pose.yaw);return c*dx+s*dy,-s*dx+c*dy
def pts(o):return [(float(p['x']),float(p['y'])) for p in o.get('points',[]) if isinstance(p,dict) and 'x'in p and 'y'in p]
def mapdata(reader,a):
    vm=reader.get_vector_map();lines=[]
    for lane in vm.get('lanes',[]):
        for k in ('centerline','left_boundary','right_boundary'):
            q=[local(x,y,a) for x,y in pts(lane.get(k,{}))]
            if q and min(math.hypot(x,y) for x,y in q)<125:lines.append((q,k))
    waits=[]
    for w in vm.get('wait_lines',[]):
        q=[local(x,y,a) for x,y in pts(w.get('polyline',{}))]
        if q and min(math.hypot(x,y) for x,y in q)<125:waits.append(q)
    return vm,lines,waits
def track(reader,groups,a):
    out=[]
    for g in groups:
        s=reader.get_ego_state_at(g.target_ns)
        if s:
            x,y=local(s.pose.x,s.pose.y,a);out.append({'ns':g.target_ns,'x':x,'y':y,'yaw':s.pose.yaw-a.pose.yaw,'speed':s.speed})
    return out
def near(rows,ns):return min(rows,key=lambda x:abs(x['ns']-ns))
def context_at(keyframes,ns):
    # Piecewise-constant formal facts: use the latest keyframe already reached.
    prior=[k for k in keyframes if k['anchor_ns']<=ns]
    return prior[-1] if prior else keyframes[0]
def esc(p):return str(p).replace("'","'\\''")
def concat(paths,stamps,p,holds):
    ds=[max(.02,min(.5,(b-a)/1e9)) for a,b in zip(stamps,stamps[1:])];ds.append(median(ds) if ds else .1);z=['ffconcat version 1.0']
    for i,(f,d) in enumerate(zip(paths,ds)):z += [f"file '{esc(f)}'",f'duration {d+holds.get(i,0):.9f}']
    z.append(f"file '{esc(paths[-1])}'");p.write_text('\n'.join(z)+'\n')
W,H,PX,TY=1920,1080,1340,900;LAY=(('front_wide',0,0),('front_tele',670,0),('cross_left',0,450),('cross_right',670,450));C={'panel':'#111b2e','text':'#f8fafc','muted':'#aebbd0','yellow':'#facc15','cyan':'#22d3ee','red':'#fb7185','blue':'#3b82f6'}
def render(g,clip,kfs,lines,waits,tr,start,end):
    im=Image.new('RGB',(W,H),'#0b1220');d=ImageDraw.Draw(im)
    for n,x,y in LAY:
        with Image.open(g.matches[n].value.image_path) as src:q=fit(src)
        im.paste(q,(x,y));d.rectangle((x,y,x+670,y+34),fill='black');d.text((x+12,y+5),pretty(n),font=font(18,True),fill='white')
    d.rectangle((PX,0,W,TY),fill=C['panel']);cur=context_at(kfs,g.target_ns);ctx=cur['road_context'];prox=cur['intersection_proximity'];at=min(abs(g.target_ns-k['anchor_ns']) for k in kfs)<120_000_000
    d.text((PX+24,20),'STEP 7 · CONTEXT TRANSITION',font=font(20,True),fill=C['muted']);d.text((PX+24,52),clip,font=font(25,True),fill=C['text']);d.rounded_rectangle((PX+24,94,W-24,166),radius=10,fill='#172554');d.text((PX+40,108),pretty(ctx),font=font(22,True),fill='white');d.text((PX+40,140),f'Proximity: {pretty(prox)}  ·  Curvature: {pretty(cur.get("road_curvature"))}  ·  Latest formal keyframe: KF{cur["index"]}',font=font(13),fill='#cbd5e1')
    bx0,by0,bx1,by1=PX+24,188,W-24,660;d.rounded_rectangle((bx0,by0,bx1,by1),radius=12,fill='#08111f',outline='#34445f',width=2);d.text((bx0+12,by0+10),'REAL MAP + FULL-CLIP EGO PATH',font=font(14,True),fill=C['text'])
    allp=[p for q,_ in lines for p in q]+[(r['x'],r['y']) for r in tr];xs=[p[0] for p in allp];ys=[p[1] for p in allp];xmin,xmax=max(-35,min(xs)),min(150,max(xs));ymin,ymax=max(-70,min(ys)),min(70,max(ys));xmin=min(xmin,-15);xmax=max(xmax,65);ymin=min(ymin,-30);ymax=max(ymax,30);iw,ih=bx1-bx0-24,by1-by0-45;s=min(iw/max(ymax-ymin,1),ih/max(xmax-xmin,1));cx=bx0+12+iw/2-s*(ymin+ymax)/2;cy=by1-10+s*xmin;sp=lambda p:(cx-s*p[1],cy-s*p[0])
    for q,k in lines:
        z=[p for p in q if xmin-8<=p[0]<=xmax+8 and ymin-8<=p[1]<=ymax+8]
        if len(z)>1:d.line([sp(p) for p in z],fill='#64748b' if k=='centerline' else '#334155',width=2)
    for q in waits:
        if len(q)>1:d.line([sp(p) for p in q],fill=C['red'],width=5)
    past=[(r['x'],r['y']) for r in tr if r['ns']<=g.target_ns]
    if len(past)>1:d.line([sp(p) for p in past],fill=C['cyan'],width=4)
    e=near(tr,g.target_ns);ex,ey=sp((e['x'],e['y']));d.ellipse((ex-7,ey-7,ex+7,ey+7),fill='white',outline=C['yellow'],width=3)
    # Keyframe timeline
    left,right=PX+28,W-28;y=716;d.line((left,y,right,y),fill='#475569',width=4)
    for k in kfs:
        x=left+(right-left)*(k['anchor_ns']-start)/max(end-start,1);color=C['yellow'] if abs(g.target_ns-k['anchor_ns'])<120_000_000 else (C['red'] if k['road_context']=='intersection' else C['blue'] if k['road_context']=='intersection_approach' else '#94a3b8');d.ellipse((x-6,y-6,x+6,y+6),fill=color);d.text((x-8,y+12),str(k['index']),font=font(11,True),fill=color)
    d.text((PX+28,762),f'CURRENT: KF{cur["index"]}  {pretty(ctx)}',font=font(17,True),fill=C['yellow'] if at else C['text']);d.text((PX+28,797),f'Ego speed: {e["speed"]:.1f} m/s  ·  Clip time: {(g.target_ns-start)/1e9:.1f} / {(end-start)/1e9:.1f} s',font=font(14),fill=C['muted']);d.text((PX+28,829),'Formal context changes only at labeled keyframes.',font=font(12),fill=C['muted'])
    d.rectangle((0,TY,W,H),fill='#08101d');seq='  →  '.join(f'KF{k["index"]} {pretty(k["road_context"])}' for k in kfs);d.text((28,934),'KEYFRAME CONTEXT SEQUENCE',font=font(18,True),fill=C['muted']);d.text((28,976),seq,font=font(15,True),fill=C['text'])
    if at:d.rectangle((PX,0,W,TY),outline=C['yellow'],width=7)
    return im
def main():
    a=argparse.ArgumentParser();a.add_argument('--clip',required=True);a.add_argument('--raw-data-root',type=Path,required=True);a.add_argument('--annotation-root',type=Path,required=True);a.add_argument('--output-root',type=Path,required=True);a.add_argument('--keyframe-hold-seconds',type=float,default=1.2);a.add_argument('--output-fps',type=int,default=30);a.add_argument('--tolerance-ms',type=float,default=DEFAULT_CAMERA_TOLERANCE_NS/1e6);o=a.parse_args();clip=cid(o.clip);ann=o.annotation_root/'annotations';kp=discover(ann,'key');sp=discover(ann,'scene');keys=sorted((x for x in load(kp) if x.get('clip_id')==clip),key=lambda x:x['anchor_ns']);sc={x['anchor_id']:x for x in load(sp)};kfs=[]
    for i,k in enumerate(keys,1):
        r=sc.get(k['anchor_id']);
        if r:kfs.append({'index':i,'anchor_ns':k['anchor_ns'],'anchor_id':k['anchor_id'],'road_context':r.get('road_context',{}).get('type'),'intersection_proximity':r.get('road_context',{}).get('intersection_proximity'),'road_curvature':r.get('road_context',{}).get('road_curvature',{}).get('type','unknown')})
    if not kfs:raise SystemExit('No Scene Facts keyframes for clip')
    reader=DrivingClipReader(o.raw_data_root/clip);groups=sync(reader,round(o.tolerance_ms*1e6));anchor=reader.get_ego_state_at(groups[0].target_ns)
    if not groups or anchor is None:raise SystemExit('No full-clip synchronized data')
    vm,lines,waits=mapdata(reader,anchor);tr=track(reader,groups,anchor);start,end=groups[0].target_ns,groups[-1].target_ns;outdir=o.output_root/clip;outdir.mkdir(parents=True,exist_ok=True);out=outdir/'step7_context_transition_full_clip.mp4'
    with tempfile.TemporaryDirectory(dir=outdir) as td:
        td=Path(td);fs=[]
        for i,g in enumerate(groups):p=td/f'f_{i:06d}.jpg';render(g,clip,kfs,lines,waits,tr,start,end).save(p,quality=94,subsampling=0);fs.append(p)
        holds={min(range(len(groups)),key=lambda i:abs(groups[i].target_ns-k['anchor_ns'])):o.keyframe_hold_seconds for k in kfs};cf=td/'f.ffconcat';concat(fs,[g.target_ns for g in groups],cf,holds);subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y','-f','concat','-safe','0','-i',str(cf),'-vf',f'fps={o.output_fps}','-c:v','libx264','-crf','18','-pix_fmt','yuv420p','-movflags','+faststart',str(out)],check=True)
    report={'clip_id':clip,'duration_s':(end-start)/1e9,'keyframes':kfs,'map_id':vm.get('map_id'),'video':str(out)};(outdir/'step7_context_transition_full_clip_report.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n');print(f'[OK] {clip}: {len(kfs)} keyframes -> {out}')
if __name__=='__main__':raise SystemExit(main())
