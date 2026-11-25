#!/usr/bin/env python3
"""Generate a Step 8 Structured CoC -> Step 9 reasoning comparison video."""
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
def recursive_strings(value,path=''):
    out=[]
    if isinstance(value,dict):
        for k,v in value.items():out.extend(recursive_strings(v,f'{path}.{k}'.strip('.')))
    elif isinstance(value,list):
        for i,v in enumerate(value):out.extend(recursive_strings(v,f'{path}[{i}]'))
    elif isinstance(value,str) and len(value.strip())>=20:out.append((path,value.strip()))
    return out
def discover(root,kind):
    found=[]
    for p in root.rglob('*.jsonl'):
        r=first(p);n=p.name.lower()
        if kind=='key':
            ok='anchor_id' in r and 'anchor_ns' in r and 'clip_id' in r and ('keyframe' in n or 'events' in r)
            keys=('keyframe_format_version','generator_version')
        elif kind=='coc':
            ok='anchor_id' in r and isinstance(r.get('structured_coc'),dict) and isinstance(r['structured_coc'].get('links'),list)
            keys=('structured_causality_format_version','generator_version')
        else:
            ok='anchor_id' in r and isinstance(r.get('reasoning_summary'),str) and bool(r['reasoning_summary'].strip()) and ('reasoning' in n or 'step9' in n)
            keys=('reasoning_format_version','generator_version')
        if ok:
            found.append((max((vk(r.get(k)) for k in keys if r.get(k)),default=(0,)),str(p),p))
    if not found:raise SystemExit(f'{kind} product not found under {root}')
    return max(found)[-1]

def looks_like_identifier(text):
    value=str(text).strip()
    # Machine identifiers such as rule IDs are not human-readable reasoning.
    return bool(re.fullmatch(r'[a-z0-9]+(?:_[a-z0-9]+){2,}(?:_v\d+)?',value.lower()))

def reasoning_text(row):
    text=row.get('reasoning_summary')
    if isinstance(text,str) and text.strip():
        return text.strip(),'reasoning_summary'
    return '',None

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
def wrap(text,width):
    words=str(text).split();lines=[];line=''
    for word in words:
        if len(line)+len(word)+1>width and line:lines.append(line);line=word
        else:line=(line+' '+word).strip()
    if line:lines.append(line)
    return lines
def node_label(nodes,node_id):
    n=nodes.get(node_id,{});typ=pretty(n.get('node_type'));val=n.get('value',{}) if isinstance(n.get('value'),dict) else {}
    if 'action' in val:return f'{typ}: {pretty(val["action"])}'
    if 'type' in val:return f'{typ}: {pretty(val["type"])}'
    if 'actor_class' in val:return f'{typ}: {pretty(val["actor_class"])}'
    return typ
def esc(p):return str(p).replace("'","'\\''")
def concat(paths,stamps,p,holdidx,hold):
    ds=[max(.02,min(.5,(b-a)/1e9)) for a,b in zip(stamps,stamps[1:])];ds.append(median(ds) if ds else .1);z=['ffconcat version 1.0']
    for i,(f,d) in enumerate(zip(paths,ds)):z += [f"file '{esc(f)}'",f'duration {d+(hold if i==holdidx else 0):.9f}']
    z.append(f"file '{esc(paths[-1])}'");p.write_text('\n'.join(z)+'\n')
W,H,PX,TY=1920,1080,1340,900;LAY=(('front_wide',0,0),('front_tele',670,0),('cross_left',0,450),('cross_right',670,450));C={'panel':'#111b2e','text':'#f8fafc','muted':'#aebbd0','yellow':'#facc15','green':'#22c55e','blue':'#3b82f6','cyan':'#22d3ee','pink':'#fb7185'}
def render(g,clip,ki,kn,coc,reason,anchor):
    im=Image.new('RGB',(W,H),'#0b1220');d=ImageDraw.Draw(im);rel=(g.target_ns-anchor)/1e9;at=abs(rel)<.16
    for n,x,y in LAY:
        with Image.open(g.matches[n].value.image_path) as src:q=fit(src)
        im.paste(q,(x,y));d.rectangle((x,y,x+670,y+34),fill='black');d.text((x+12,y+5),pretty(n),font=font(18,True),fill='white')
    d.rectangle((PX,0,W,TY),fill=C['panel']);nodes={n['node_id']:n for n in coc['structured_coc'].get('nodes',[])};links=coc['structured_coc'].get('links',[])
    d.text((PX+24,18),'STEP 8 → STEP 9',font=font(21,True),fill=C['muted']);d.text((PX+24,52),f'{clip.replace("_", " ").upper()} · KEYFRAME {ki}/{kn}',font=font(23,True),fill=C['text'])
    d.rounded_rectangle((PX+24,92,W-24,126),radius=8,fill='#172554');d.text((PX+38,100),'MACHINE-READABLE STRUCTURED CoC',font=font(14,True),fill='white')
    y=140
    for link in links[:3]:
        src=node_label(nodes,link.get('source_node_id'));tgt=node_label(nodes,link.get('target_node_id'));relation=pretty(link.get('relation'));confidence=pretty(link.get('confidence'));color=C['green'] if link.get('confidence')=='supported' else C['yellow']
        d.rounded_rectangle((PX+24,y,W-24,y+92),radius=8,fill='#08111f',outline=color,width=2);d.text((PX+36,y+8),src,font=font(12,True),fill=C['text']);d.text((PX+36,y+31),f'→ {relation} →',font=font(13,True),fill=color);d.text((PX+36,y+54),tgt,font=font(12,True),fill=C['text']);d.text((W-126,y+8),confidence,font=font(10,True),fill=color);y+=101
    y=max(y+8,462);d.rounded_rectangle((PX+24,y,W-24,y+38),radius=8,fill='#164e63');d.text((PX+38,y+10),'HUMAN-READABLE REASONING',font=font(14,True),fill='white');y+=52
    reason_lines=wrap(reason,53)[:10];d.rounded_rectangle((PX+24,y,W-24,844),radius=10,fill='#0f1b30',outline=C['cyan'],width=2);d.multiline_text((PX+40,y+18),'\n'.join(reason_lines),font=font(15),fill=C['text'],spacing=8)
    d.text((PX+34,858),'Step 9 is for review and explanation; Step 8 remains the formal structured source.',font=font(10),fill=C['muted'])
    d.rectangle((0,TY,W,H),fill='#08101d');d.text((28,930),f'TIME FROM KEYFRAME  {rel:+.2f} s',font=font(25,True),fill=C['yellow'] if at else C['text']);d.text((28,982),'Both Step 8 and Step 9 records are frozen at the highlighted keyframe.',font=font(18),fill=C['muted'])
    if at:d.rectangle((PX,0,W,TY),outline=C['yellow'],width=7)
    return im
def main():
    p=argparse.ArgumentParser();p.add_argument('--clip',required=True);p.add_argument('--keyframe-index',type=int,required=True);p.add_argument('--raw-data-root',type=Path,required=True);p.add_argument('--annotation-root',type=Path,required=True);p.add_argument('--output-root',type=Path,required=True);p.add_argument('--before-seconds',type=float,default=2);p.add_argument('--after-seconds',type=float,default=5);p.add_argument('--anchor-hold-seconds',type=float,default=3);p.add_argument('--output-fps',type=int,default=30);p.add_argument('--tolerance-ms',type=float,default=DEFAULT_CAMERA_TOLERANCE_NS/1e6);a=p.parse_args();clip=cid(a.clip);root=a.annotation_root/'annotations';kp=discover(root,'key');cp=discover(root,'coc');rp=discover(root,'reason');keys=sorted((x for x in load(kp) if x.get('clip_id')==clip),key=lambda x:x['anchor_ns'])
    if not 1<=a.keyframe_index<=len(keys):raise SystemExit(f'{clip} has {len(keys)} keyframes; requested {a.keyframe_index}')
    key=keys[a.keyframe_index-1];coc=next((x for x in load(cp) if x.get('anchor_id')==key['anchor_id']),None);reason_row=next((x for x in load(rp) if x.get('anchor_id')==key['anchor_id']),None)
    if coc is None:raise SystemExit('Structured CoC record not found')
    if reason_row is None:raise SystemExit(f'Step 9 reasoning record not found for {key["anchor_id"]} in {rp}')
    reason,path=reasoning_text(reason_row)
    if not reason:raise SystemExit('Step 9 record contains no human-readable reasoning text')
    reader=DrivingClipReader(a.raw_data_root/clip);groups=sync(reader,key['anchor_ns'],round(a.before_seconds*1e9),round(a.after_seconds*1e9),round(a.tolerance_ms*1e6))
    if not groups:raise SystemExit('No synchronized camera frames')
    outdir=a.output_root/clip/f'keyframe_{a.keyframe_index:03d}';outdir.mkdir(parents=True,exist_ok=True);out=outdir/'step9_reasoning_comparison_showcase_v03.mp4'
    with tempfile.TemporaryDirectory(dir=outdir) as td:
        td=Path(td);fs=[]
        for i,g in enumerate(groups):q=td/f'f_{i:06d}.jpg';render(g,clip,a.keyframe_index,len(keys),coc,reason,key['anchor_ns']).save(q,quality=94,subsampling=0);fs.append(q)
        near=min(range(len(groups)),key=lambda i:abs(groups[i].target_ns-key['anchor_ns']));cf=td/'f.ffconcat';concat(fs,[g.target_ns for g in groups],cf,near,a.anchor_hold_seconds);subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y','-f','concat','-safe','0','-i',str(cf),'-vf',f'fps={a.output_fps}','-c:v','libx264','-crf','18','-pix_fmt','yuv420p','-movflags','+faststart',str(out)],check=True)
    report={'tool_version':'step9_reasoning_comparison_showcase_v03','clip_id':clip,'keyframe_index':a.keyframe_index,'anchor_id':key['anchor_id'],'structured_causality':coc,'reasoning':reason_row,'reasoning_text_path':path,'reasoning_text':reason,'resolved_files':{'keyframes':str(kp),'structured_causality':str(cp),'reasoning':str(rp)},'video':str(out)};(outdir/'step9_reasoning_comparison_showcase_report_v03.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n');print(f'[INFO] reasoning file: {rp}');print(f'[INFO] reasoning text field: {path}');print(f'[OK] {clip} keyframe {a.keyframe_index}/{len(keys)} -> {out}')
if __name__=='__main__':raise SystemExit(main())
