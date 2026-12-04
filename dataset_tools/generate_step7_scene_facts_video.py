#!/usr/bin/env python3
"""Generate a Step 7 anchor-review video from formal Scene Facts and evidence."""
from __future__ import annotations
import argparse,json,math,re,subprocess,sys,tempfile
from pathlib import Path
from statistics import median
from PIL import Image,ImageDraw,ImageFont

def tools_root():
    for p in [Path(__file__).resolve().parent,Path.cwd(),*Path.cwd().parents,Path('/home/lab/alpamayo_like_dataset/dataset_tools')]:
        if (p/'step2/clip_reader.py').is_file(): return p
        if (p/'dataset_tools/step2/clip_reader.py').is_file(): return p/'dataset_tools'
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
def clipid(v):return v if v.startswith('test_clip_') else f'test_clip_{int(v):03d}'
def vkey(x):return tuple(int(n) for n in re.findall(r'\d+',str(x or ''))) or (0,)
def discover(root,kind):
    found=[]
    for p in root.rglob('*.jsonl'):
        r=first(p)
        if kind=='keyframes':ok='anchor_id'in r and 'anchor_ns'in r and 'clip_id'in r and ('keyframe'in p.name.lower() or 'events'in r)
        elif kind=='scene':ok=p.name == 'scene_facts.jsonl' and 'actor_context' in r and 'road_context' in r
        else:ok=False
        if ok:found.append((max((vkey(r.get(k)) for k in ('scene_fact_format_version','keyframe_format_version','generator_version') if r.get(k)),default=(0,)),str(p),p))
    if not found:raise SystemExit(f'{kind} product not found under {root}')
    return sorted(found, key=lambda item: (Path(item[-1]).name not in {'scene_facts.jsonl','ego_road_features.jsonl','keyframes.jsonl'}, str(item[-1])))[0][-1]
def records_for_anchor(root,anchor):
    projection=[];occlusion=[];road=[]
    for p in root.rglob('*.jsonl'):
        n=p.name.lower()
        target=projection if 'projection_evidence' in n else occlusion if 'geometric_occlusion_evidence' in n else road if 'actor_road_features' in n else None
        if target is None:continue
        for r in load(p):
            if r.get('anchor_id')==anchor:target.append(r)
    return projection,occlusion,road
def sync(reader,anchor,before,after,tol):
    out=[];used={n:set() for n in CAMERA_NAMES}
    for t in reader.camera_indexes['front_wide'].timestamps_ns:
        if t<anchor-before or t>anchor+after:continue
        g=synchronize_cameras_at(reader.camera_indexes,t,tolerance_ns=tol,prefer_exact=True)
        if g is None or any(g.matches[n].index in used[n] for n in CAMERA_NAMES):continue
        for n in CAMERA_NAMES:used[n].add(g.matches[n].index)
        out.append(g)
    return out
def font(n,b=False):
    for p in [f"/usr/share/fonts/truetype/dejavu/DejaVuSans{'-Bold' if b else ''}.ttf",f"/usr/share/fonts/truetype/liberation2/LiberationSans{'-Bold' if b else '-Regular'}.ttf"]:
        if Path(p).is_file():return ImageFont.truetype(p,n)
    return ImageFont.load_default()
def fit(im,w=670,h=450):
    im=im.convert('RGB');im.thumbnail((w,h),Image.Resampling.LANCZOS);o=Image.new('RGB',(w,h),'black');o.paste(im,((w-im.width)//2,(h-im.height)//2));return o
def pretty(x):return str(x or 'unknown').replace('_',' ').upper()
def choose_actor(scene,requested=None):
    groups=(('lead_actors','LEAD'),('left_nearby_actors','LEFT NEARBY'),('right_nearby_actors','RIGHT NEARBY'))
    choices=[]
    for key,label in groups:
        for a in scene['actor_context'].get(key,[]):choices.append((a,label))
    if requested:
        hit=next(((a,l) for a,l in choices if str(a.get('track_id'))==str(requested)),None)
        if not hit:raise SystemExit(f'actor track {requested} is not selected in Scene Facts')
        return hit
    usable=next(((a,l) for a,l in choices if a.get('quality_status')=='usable'),None)
    return usable or (choices[0] if choices else (None,'NONE'))
def poly_points(obj):return [(float(p['x']),float(p['y'])) for p in obj.get('points',[]) if 'x'in p and 'y'in p]
def local(x,y,a):
    dx=x-a.pose.x;dy=y-a.pose.y;c=math.cos(a.pose.yaw);s=math.sin(a.pose.yaw);return c*dx+s*dy,-s*dx+c*dy
def map_lanes(reader,a,radius=90):
    out=[];vm=reader.get_vector_map()
    for lane in vm.get('lanes',[]):
        c=[local(x,y,a) for x,y in poly_points(lane.get('centerline',{}))]
        if c and min(math.hypot(x,y) for x,y in c)<=radius:out.append(c)
    return out,vm
def esc(p):return str(p).replace("'","'\\''")
def ffconcat(paths,stamps,path,holdidx,hold):
    ds=[max(.02,min(.5,(b-a)/1e9)) for a,b in zip(stamps,stamps[1:])];ds.append(median(ds) if ds else .1);lines=['ffconcat version 1.0']
    for i,(p,dur) in enumerate(zip(paths,ds)):lines += [f"file '{esc(p)}'",f'duration {dur+(hold if i==holdidx else 0):.9f}']
    lines.append(f"file '{esc(paths[-1])}'");path.write_text('\n'.join(lines)+'\n')
def draw_evidence_brackets(draw,box,color,width=5):
    left,top,right,bottom=box
    length=max(16,min(42,(right-left)*0.18,(bottom-top)*0.18))
    segments=[((left,top+length),(left,top),(left+length,top)),((right-length,top),(right,top),(right,top+length)),((left,bottom-length),(left,bottom),(left+length,bottom)),((right-length,bottom),(right,bottom),(right,bottom-length))]
    for a,b,c in segments:
        draw.line((a,b,c),fill=color,width=width,joint='curve')

W,H,PX,TY=1920,1080,1340,900
C={'bg':'#0b1220','panel':'#111b2e','text':'#f7fafc','muted':'#aebbd0','line':'#34445f','blue':'#3b82f6','cyan':'#22d3ee','yellow':'#facc15','green':'#22c55e','orange':'#fb923c'}
LAY=(('front_wide',0,0),('front_tele',670,0),('cross_left',0,450),('cross_right',670,450))
def render(g,clip,ki,kn,scene,actor,role,projections,occlusion,lanes,anchor_state,anchor_ns):
    im=Image.new('RGB',(W,H),C['bg']);d=ImageDraw.Draw(im);rel=(g.target_ns-anchor_ns)/1e9;at_anchor=abs(rel)<0.16
    for name,x,y in LAY:
        with Image.open(g.matches[name].value.image_path) as src:
            source_width,source_height=src.size
            pane=fit(src)
        im.paste(pane,(x,y));d.rectangle((x,y,x+670,y+34),fill='black');d.text((x+12,y+5),pretty(name),font=font(18,True),fill='white')
        if at_anchor and actor:
            pr=next((r for r in projections if r.get('camera_name')==name and str(r.get('track_id'))==str(actor['track_id']) and r.get('projection_valid')),None)
            if pr:
                b=pr.get('clipped_bbox') or pr.get('projected_bbox')
                scale=min(670/source_width,450/source_height)
                display_width=source_width*scale;display_height=source_height*scale
                offset_x=x+(670-display_width)/2;offset_y=y+(450-display_height)/2
                left=max(offset_x,offset_x+b['min_u']*scale);top=max(offset_y,offset_y+b['min_v']*scale)
                right=min(offset_x+display_width,offset_x+b['max_u']*scale);bottom=min(offset_y+display_height,offset_y+b['max_v']*scale)
                # Convert the conservative projected cuboid into a presentation box centered
                # on the same evidence. Near vehicles need a materially tighter box,
                # especially in front_tele where adjacent traffic otherwise gets included.
                box_width=right-left;box_height=bottom-top
                center_x=(left+right)/2;center_y=(top+bottom)/2
                if name=='front_tele':
                    target_width=box_width*0.62;target_height=box_height*0.88
                else:
                    target_width=box_width*0.78;target_height=box_height*0.90
                left=center_x-target_width/2;right=center_x+target_width/2
                top=center_y-target_height/2;bottom=center_y+target_height/2
                left=max(offset_x,left);right=min(offset_x+display_width,right)
                top=max(offset_y,top);bottom=min(offset_y+display_height,bottom)
                box=(left,top,right,bottom);d.rectangle(box,outline=C['yellow'],width=4);d.text((box[0],max(y+36,box[1]-24)),f"ID {actor['track_id']} · {role}",font=font(14,True),fill=C['yellow'])
    d.rectangle((PX,0,W,TY),fill=C['panel']);d.text((PX+25,20),'STEP 7 · SCENE FACTS',font=font(22,True),fill=C['muted']);d.text((PX+25,55),f'{clip}  ·  KEYFRAME {ki}/{kn}',font=font(24,True),fill=C['text'])
    rc=scene['road_context'];d.rounded_rectangle((PX+25,100,W-25,175),radius=10,fill='#172554');d.text((PX+42,115),f"ROAD  {pretty(rc.get('type'))}",font=font(20,True),fill='white');d.text((PX+42,145),f"Intersection: {pretty(rc.get('intersection_proximity'))}   Quality: {pretty(rc.get('quality_status'))}",font=font(13),fill='#cbd5e1');curve=rc.get('road_curvature',{});d.text((PX+300,115),f"CURVATURE  {pretty(curve.get('type'))}",font=font(16,True),fill=C['cyan']);d.text((PX+300,145),f"Heading: {curve.get('signed_heading_change_deg') if curve.get('signed_heading_change_deg') is not None else 'N/A'} deg",font=font(12),fill='#cbd5e1')
    bx0,by0,bx1,by1=PX+25,195,W-25,545;d.rounded_rectangle((bx0,by0,bx1,by1),radius=12,fill='#08111f',outline=C['line'],width=2);d.text((bx0+12,by0+10),'REAL MAP + STRUCTURED ACTOR POSITION',font=font(14,True),fill=C['text'])
    points=[p for l in lanes for p in l]+[(0,0)]
    if actor:points.append((actor['relative_x_m'],actor['relative_y_m']))
    xs=[p[0] for p in points];ys=[p[1] for p in points];xmin,xmax=max(-25,min(xs)),min(110,max(xs));ymin,ymax=max(-45,min(ys)),min(45,max(ys));xmin=min(xmin,-10);xmax=max(xmax,40);ymin=min(ymin,-20);ymax=max(ymax,20)
    iw,ih=bx1-bx0-24,by1-by0-45;scale=min(iw/max(ymax-ymin,1),ih/max(xmax-xmin,1));cx=bx0+12+iw/2-scale*(ymin+ymax)/2;cy=by1-10+scale*xmin
    sp=lambda p:(cx-scale*p[1],cy-scale*p[0])
    for l in lanes:
        vis=[p for p in l if xmin-10<=p[0]<=xmax+10 and ymin-10<=p[1]<=ymax+10]
        if len(vis)>1:d.line([sp(p) for p in vis],fill='#475569',width=2)
    ex,ey=sp((0,0));d.polygon([(ex,ey-10),(ex-7,ey+7),(ex+7,ey+7)],fill='white',outline=C['yellow'])
    if actor:
        ax,ay=sp((actor['relative_x_m'],actor['relative_y_m']));d.line((ex,ey,ax,ay),fill=C['cyan'],width=2);d.ellipse((ax-8,ay-8,ax+8,ay+8),fill=C['orange'],outline='white',width=2);d.text((ax+10,ay-8),f"ID {actor['track_id']}",font=font(12,True),fill=C['orange'])
    if actor:
        d.text((PX+25,565),f"SELECTED ACTOR  {actor['track_id']}  ·  {role}",font=font(18,True),fill=C['yellow'])
        lines=[f"Class: {pretty(actor.get('actor_class'))}  ·  Position: {pretty(actor.get('relative_position'))}",f"Distance: {actor.get('distance_m',0):.1f} m ({pretty(actor.get('relative_distance'))})",f"Direction: {pretty(actor.get('lane_direction_relation'))}",f"Relative speed: {pretty(actor.get('relative_speed_category'))}  ·  Trend: {pretty(actor.get('distance_trend'))}",f"Visible: {', '.join(actor.get('visible_in_cameras',[])) or 'none'}  ·  Quality: {pretty(actor.get('quality_status'))}"]
        for i,t in enumerate(lines):d.text((PX+25,600+i*31),t,font=font(14, i==4),fill=C['text'] if i<4 else C['green'])
    q=scene.get('quality',{});d.text((PX+25,775),f"SCENE QUALITY  {pretty(q.get('status'))}",font=font(16,True),fill=C['green'] if q.get('status')=='usable' else C['yellow']);d.text((PX+25,808),f"Current and past inputs only · Anchor facts are frozen",font=font(13),fill=C['muted'])
    d.rectangle((0,TY,W,H),fill='#08101d');d.text((28,930),f'TIME FROM KEYFRAME  {rel:+.2f} s',font=font(25,True),fill=C['yellow'] if at_anchor else C['text']);d.text((28,982),'Boxes and structured facts are shown at the keyframe only; surrounding frames provide temporal context.',font=font(18),fill=C['muted'])
    if at_anchor:d.rectangle((PX,0,W,TY),outline=C['yellow'],width=7)
    return im

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--clip',required=True);ap.add_argument('--keyframe-index',type=int,required=True);ap.add_argument('--raw-data-root',type=Path,required=True);ap.add_argument('--annotation-root',type=Path,required=True);ap.add_argument('--output-root',type=Path,required=True);ap.add_argument('--actor-track-id');ap.add_argument('--before-seconds',type=float,default=2);ap.add_argument('--after-seconds',type=float,default=5);ap.add_argument('--anchor-hold-seconds',type=float,default=2);ap.add_argument('--output-fps',type=int,default=30);ap.add_argument('--tolerance-ms',type=float,default=DEFAULT_CAMERA_TOLERANCE_NS/1e6);a=ap.parse_args()
    cid=clipid(a.clip);ann=a.annotation_root.resolve()/'annotations';keyp=discover(ann,'keyframes');scenep=discover(ann,'scene');keys=sorted((r for r in load(keyp) if r.get('clip_id')==cid),key=lambda r:r['anchor_ns'])
    if not 1<=a.keyframe_index<=len(keys):raise SystemExit(f'{cid} has {len(keys)} keyframes; requested {a.keyframe_index}')
    key=keys[a.keyframe_index-1];scene=next((r for r in load(scenep) if r.get('anchor_id')==key['anchor_id']),None)
    if not scene:raise SystemExit('Scene Facts record not found')
    actor,role=choose_actor(scene,a.actor_track_id);projection,occlusion,road=records_for_anchor(ann,key['anchor_id']);reader=DrivingClipReader(a.raw_data_root.resolve()/cid);groups=sync(reader,key['anchor_ns'],round(a.before_seconds*1e9),round(a.after_seconds*1e9),round(a.tolerance_ms*1e6))
    if not groups:raise SystemExit('No synchronized camera frames')
    anchor_state=reader.get_ego_state_at(key['anchor_ns'])
    if not anchor_state:raise SystemExit('No Ego state at keyframe')
    lanes,vm=map_lanes(reader,anchor_state);outdir=a.output_root.resolve()/cid/f'keyframe_{a.keyframe_index:03d}';outdir.mkdir(parents=True,exist_ok=True);out=outdir/'step7_scene_facts_showcase.mp4'
    with tempfile.TemporaryDirectory(dir=outdir) as td:
        td=Path(td);frames=[]
        for i,g in enumerate(groups):
            p=td/f'f_{i:06d}.jpg';render(g,cid,a.keyframe_index,len(keys),scene,actor,role,projection,occlusion,lanes,anchor_state,key['anchor_ns']).save(p,quality=94,subsampling=0);frames.append(p)
        cf=td/'f.ffconcat';near=min(range(len(groups)),key=lambda i:abs(groups[i].target_ns-key['anchor_ns']));ffconcat(frames,[g.target_ns for g in groups],cf,near,a.anchor_hold_seconds);subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y','-f','concat','-safe','0','-i',str(cf),'-vf',f'fps={a.output_fps}','-c:v','libx264','-crf','18','-pix_fmt','yuv420p','-movflags','+faststart',str(out)],check=True)
    report={'clip_id':cid,'keyframe_index':a.keyframe_index,'anchor_id':key['anchor_id'],'selected_actor':actor,'selected_role':role,'scene_facts':scene,'resolved_files':{'keyframes':str(keyp),'scene_facts':str(scenep)},'map_id':vm.get('map_id'),'projection_record_count':len(projection),'occlusion_record_count':len(occlusion),'actor_road_record_count':len(road),'video':str(out)};(outdir/'step7_scene_facts_showcase_report.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n');print(f"[OK] {cid} keyframe {a.keyframe_index}/{len(keys)} actor {actor.get('track_id') if actor else 'none'} -> {out}")
if __name__=='__main__':raise SystemExit(main())
