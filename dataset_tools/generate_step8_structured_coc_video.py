#!/usr/bin/env python3
"""Generate a Step 8 Structured CoC showcase video for one keyframe."""
from __future__ import annotations
import argparse,json,re,subprocess,sys,tempfile
from pathlib import Path
from statistics import median
from PIL import Image,ImageDraw,ImageFont

def tools_root():
    for p in [Path(__file__).resolve().parent,Path.cwd(),*Path.cwd().parents,Path('/home/lab/alpamayo_like_dataset/dataset_tools')]:
        q=p if (p/'step2/clip_reader.py').is_file() else p/'dataset_tools'
        if (q/'step2/clip_reader.py').is_file():return q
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
def vk(x):return tuple(int(n) for n in re.findall(r'\d+',str(x or ''))) or (0,)
def discover(root,kind):
    found=[]
    for p in root.rglob('*.jsonl'):
        r=first(p);n=p.name.lower()
        if kind=='key':ok='anchor_id'in r and 'anchor_ns'in r and 'clip_id'in r and ('keyframe'in n or 'events'in r)
        else:ok='anchor_id'in r and isinstance(r.get('structured_coc'),dict) and isinstance(r['structured_coc'].get('links'),list)
        if ok:found.append((max((vk(r.get(k)) for k in ('structured_causality_format_version','keyframe_format_version','generator_version') if r.get(k)),default=(0,)),str(p),p))
    if not found:raise SystemExit(f'{kind} product not found under {root}')
    return max(found)[-1]
def cid(v):return v if v.startswith('test_clip_') else f'test_clip_{int(v):03d}'
def font(n,b=False):
    p=f"/usr/share/fonts/truetype/dejavu/DejaVuSans{'-Bold' if b else ''}.ttf";return ImageFont.truetype(p,n) if Path(p).is_file() else ImageFont.load_default()
def fit(im,w=670,h=450):
    im=im.convert('RGB');im.thumbnail((w,h),Image.Resampling.LANCZOS);o=Image.new('RGB',(w,h),'black');o.paste(im,((w-im.width)//2,(h-im.height)//2));return o
def pretty(x):return str(x or 'unknown').replace('_',' ').upper()
def sync(reader,anchor,before,after,tol):
    out=[];used={n:set() for n in CAMERA_NAMES}
    for t in reader.camera_indexes['front_wide'].timestamps_ns:
        if t<anchor-before or t>anchor+after:continue
        g=synchronize_cameras_at(reader.camera_indexes,t,tolerance_ns=tol,prefer_exact=True)
        if g is None or any(g.matches[n].index in used[n] for n in CAMERA_NAMES):continue
        for n in CAMERA_NAMES:used[n].add(g.matches[n].index)
        out.append(g)
    return out
def node_map(row):return {n['node_id']:n for n in row['structured_coc'].get('nodes',[])}
def value(node):return node.get('value',{}) if isinstance(node,dict) and isinstance(node.get('value'),dict) else {}
def wrap(draw,text,xy,max_chars,font_obj,fill,spacing=4):
    words=str(text).split();lines=[];line=''
    for w in words:
        if len(line)+len(w)+1>max_chars and line:lines.append(line);line=w
        else:line=(line+' '+w).strip()
    if line:lines.append(line)
    draw.multiline_text(xy,'\n'.join(lines),font=font_obj,fill=fill,spacing=spacing)
def esc(p):return str(p).replace("'","'\\''")
def concat(paths,stamps,p,holdidx,hold):
    ds=[max(.02,min(.5,(b-a)/1e9)) for a,b in zip(stamps,stamps[1:])];ds.append(median(ds) if ds else .1);z=['ffconcat version 1.0']
    for i,(f,d) in enumerate(zip(paths,ds)):z += [f"file '{esc(f)}'",f'duration {d+(hold if i==holdidx else 0):.9f}']
    z.append(f"file '{esc(paths[-1])}'");p.write_text('\n'.join(z)+'\n')
W,H,PX,TY=1920,1080,1340,900;LAY=(('front_wide',0,0),('front_tele',670,0),('cross_left',0,450),('cross_right',670,450));C={'panel':'#111b2e','text':'#f8fafc','muted':'#aebbd0','yellow':'#facc15','green':'#22c55e','blue':'#3b82f6','cyan':'#22d3ee','pink':'#fb7185'}
def render(g,clip,ki,kn,row,anchor):
    im=Image.new('RGB',(W,H),'#0b1220');d=ImageDraw.Draw(im);rel=(g.target_ns-anchor)/1e9;at=abs(rel)<.16
    for n,x,y in LAY:
        with Image.open(g.matches[n].value.image_path) as src:q=fit(src)
        im.paste(q,(x,y));d.rectangle((x,y,x+670,y+34),fill='black');d.text((x+12,y+5),pretty(n),font=font(18,True),fill='white')
    d.rectangle((PX,0,W,TY),fill=C['panel']);nodes=node_map(row);links=row['structured_coc'].get('links',[])
    quality=pretty((row.get('quality') or {}).get('status'));eligible=(row.get('quality') or {}).get('training_eligible',False)
    d.text((PX+24,14),'STEP 8 · PREDEFINED DECISION CONTEXT',font=font(19,True),fill=C['muted']);d.text((PX+24,44),f'{clip} · KEYFRAME {ki}/{kn}',font=font(21,True),fill=C['text'])
    qc=C['green'] if eligible else '#ef4444';d.rounded_rectangle((PX+24,76,W-24,128),radius=10,fill='#172554');d.text((PX+40,91),f'QUALITY {quality} · TRAINING {"ELIGIBLE" if eligible else "EXCLUDED"}',font=font(16,True),fill=qc)

    def describe(node):
        kind=node.get('node_type');v=value(node)
        if kind=='navigation_intent':return f"NAVIGATION · {pretty(v.get('action'))}"
        if kind=='road_context':return f"ROAD · {pretty(v.get('type'))} · {pretty(v.get('intersection_proximity'))}"
        if kind=='actor_state':
            ref=v.get('actor_ref') or {};role=pretty(ref.get('scene_role'))
            return f"{role} · {pretty(v.get('actor_class'))} T{ref.get('track_id','?')} · {pretty(v.get('relative_distance'))} · {pretty(v.get('distance_trend'))}"
        return pretty(kind)
    def context_nodes(target):
        ids=[]
        for link in links:
            if link.get('target_node_id')==target and link.get('relation')=='relevant_to':ids.append(link.get('source_node_id'))
        return [nodes[node_id] for node_id in ids if node_id in nodes]
    def decision_value(node_type):
        return value(next((node for node in nodes.values() if node.get('node_type')==node_type),{})).get('action')
    def section(top,title,target,decision_type,color,max_items):
        bottom=top+356;d.rounded_rectangle((PX+20,top,W-20,bottom),radius=12,fill='#0f1b30',outline=color,width=3)
        d.text((PX+36,top+14),title,font=font(18,True),fill=color);d.text((PX+36,top+48),'DEFINED RELEVANT CONTEXT',font=font(11,True),fill=C['muted'])
        items=context_nodes(target);y=top+73
        if not items:d.text((PX+44,y),'No context nodes assigned',font=font(14),fill=C['muted'])
        for node in items[:max_items]:
            d.ellipse((PX+38,y+7,PX+48,y+17),fill=color);wrap(d,describe(node),(PX+58,y),49,font(13,True),C['text'],2);y+=43
        if len(items)>max_items:d.text((PX+58,y),f'+ {len(items)-max_items} MORE CONTEXT NODES',font=font(11,True),fill=C['muted'])
        ry=bottom-78;d.line((PX+36,ry-14,W-36,ry-14),fill='#334155',width=2);d.text((PX+36,ry),'RESULT · META-ACTION',font=font(11,True),fill=C['muted']);d.text((PX+36,ry+24),pretty(decision_value(decision_type)),font=font(22,True),fill=color)
    section(144,'LATERAL','decision_lateral','lateral_decision',C['cyan'],5)
    section(518,'LONGITUDINAL','decision_longitudinal','longitudinal_decision',C['yellow'],5)
    d.rectangle((0,TY,W,H),fill='#08101d');d.text((28,930),f'TIME FROM KEYFRAME  {rel:+.2f} s',font=font(25,True),fill=C['yellow'] if at else C['text']);d.text((28,982),'Links indicate predefined relevance, not an inferred causal mechanism.',font=font(18),fill=C['muted'])
    if at:d.rectangle((PX,0,W,TY),outline=C['yellow'],width=7)
    return im
def main():
    ap=argparse.ArgumentParser();ap.add_argument('--clip',required=True);ap.add_argument('--keyframe-index',type=int,required=True);ap.add_argument('--raw-data-root',type=Path,required=True);ap.add_argument('--annotation-root',type=Path,required=True);ap.add_argument('--output-root',type=Path,required=True);ap.add_argument('--before-seconds',type=float,default=2);ap.add_argument('--after-seconds',type=float,default=5);ap.add_argument('--anchor-hold-seconds',type=float,default=2);ap.add_argument('--output-fps',type=int,default=30);ap.add_argument('--tolerance-ms',type=float,default=DEFAULT_CAMERA_TOLERANCE_NS/1e6);a=ap.parse_args();clip=cid(a.clip);root=a.annotation_root/'annotations';kp=discover(root,'key');cp=discover(root,'coc');keys=sorted((x for x in load(kp) if x.get('clip_id')==clip),key=lambda x:x['anchor_ns'])
    if not 1<=a.keyframe_index<=len(keys):raise SystemExit(f'{clip} has {len(keys)} keyframes; requested {a.keyframe_index}')
    key=keys[a.keyframe_index-1];row=next((x for x in load(cp) if x.get('anchor_id')==key['anchor_id']),None)
    if row is None:raise SystemExit('Structured CoC record not found')
    reader=DrivingClipReader(a.raw_data_root/clip);groups=sync(reader,key['anchor_ns'],round(a.before_seconds*1e9),round(a.after_seconds*1e9),round(a.tolerance_ms*1e6))
    if not groups:raise SystemExit('No synchronized camera frames')
    outdir=a.output_root/clip/f'keyframe_{a.keyframe_index:03d}';outdir.mkdir(parents=True,exist_ok=True);out=outdir/'step8_structured_coc_showcase_v03.mp4'
    with tempfile.TemporaryDirectory(dir=outdir) as td:
        td=Path(td);fs=[]
        for i,g in enumerate(groups):p=td/f'f_{i:06d}.jpg';render(g,clip,a.keyframe_index,len(keys),row,key['anchor_ns']).save(p,quality=94,subsampling=0);fs.append(p)
        near=min(range(len(groups)),key=lambda i:abs(groups[i].target_ns-key['anchor_ns']));cf=td/'f.ffconcat';concat(fs,[g.target_ns for g in groups],cf,near,a.anchor_hold_seconds);subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y','-f','concat','-safe','0','-i',str(cf),'-vf',f'fps={a.output_fps}','-c:v','libx264','-crf','18','-pix_fmt','yuv420p','-movflags','+faststart',str(out)],check=True)
    report={'tool_version':'step8_structured_coc_showcase_v03','clip_id':clip,'keyframe_index':a.keyframe_index,'anchor_id':key['anchor_id'],'structured_causality':row,'resolved_files':{'keyframes':str(kp),'structured_causality':str(cp)},'video':str(out)};(outdir/'step8_structured_coc_showcase_report_v01.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n');print(f'[OK] {clip} keyframe {a.keyframe_index}/{len(keys)} -> {out}')
if __name__=='__main__':raise SystemExit(main())
