
#!/usr/bin/env python3
"""Build, validate, summarize, and contract Step 8 structured context records."""
from __future__ import annotations
import argparse,hashlib,json,os,sys,time
from collections import Counter
from pathlib import Path
from typing import Any,Iterable,Mapping
from jsonschema import Draft202012Validator
from .context import build_structured_context
from .contract import Step8Paths,load_and_validate_inputs
OUTPUT_NAME="structured_context.jsonl"; SCHEMA_NAME="structured_context_schema.json"; SUMMARY_NAME="step8_structured_context_summary.json"; CONTRACT_NAME="structured_context_contract.json"
def canonical_json(v): return json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(",",":"))
def sha256_file(p):
 d=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''): d.update(b)
 return d.hexdigest()
def structured_context_schema():
 q={"type":"string","enum":["usable","partial","unknown","excluded"]}; sq={"type":"string","enum":["usable","unknown"]}; text={"type":"string","minLength":1}
 return {"$schema":"https://json-schema.org/draft/2020-12/schema","$id":SCHEMA_NAME,"title":"AlpaSim Structured Context","type":"object","additionalProperties":False,"required":["anchor_id","clip_id","anchor_ns","structured_context","evidence_refs","quality"],"properties":{"anchor_id":text,"clip_id":text,"anchor_ns":{"type":"integer","minimum":0},"structured_context":{"type":"object","additionalProperties":False,"required":["keyframe_context","scene_facts","navigation_intent","meta_action"],"properties":{"keyframe_context":{"type":"object"},"scene_facts":{"type":"object"},"navigation_intent":{"type":"object"},"meta_action":{"type":"object"}}},"evidence_refs":{"type":"object","additionalProperties":False,"required":["keyframe_anchor_id","navigation_anchor_id","scene_fact_anchor_id","meta_action_anchor_id"],"properties":{k:text for k in ("keyframe_anchor_id","navigation_anchor_id","scene_fact_anchor_id","meta_action_anchor_id")}},"quality":{"type":"object","additionalProperties":False,"required":["status","training_eligible","source_quality","reasons"],"properties":{"status":q,"training_eligible":{"type":"boolean"},"source_quality":{"type":"object","additionalProperties":False,"required":["navigation","scene_facts","meta_action"],"properties":{k:sq for k in ("navigation","scene_facts","meta_action")}},"reasons":{"type":"array","items":text,"uniqueItems":True}}}}}
def validate_record_invariants(r):
 a=r["anchor_id"]
 if any(v!=a for v in r["evidence_refs"].values()): raise ValueError(f"evidence reference mismatch for {a}")
 c=r["structured_context"]
 if "links" in c or "nodes" in c: raise ValueError(f"graph fields are forbidden for {a}")
 if "road_curvature" not in c["scene_facts"].get("road_context",{}): raise ValueError(f"road_curvature missing for {a}")
 if "split" in c["scene_facts"].get("road_context",{}): raise ValueError(f"split is forbidden for {a}")
def summarize(rows):
 rows=list(rows); return {"record_count":len(rows),"quality_status_counts":dict(sorted(Counter(r["quality"]["status"] for r in rows).items())),"training_eligible_count":sum(r["quality"]["training_eligible"] for r in rows),"road_curvature_type_counts":dict(sorted(Counter(r["structured_context"]["scene_facts"]["road_context"]["road_curvature"]["type"] for r in rows).items()))}
def output_paths(p): return {"output":p.data_root/'annotations'/OUTPUT_NAME,"schema":p.data_root/'schemas'/SCHEMA_NAME,"summary":p.data_root/'reports'/SUMMARY_NAME,"contract":p.data_root/'manifests'/CONTRACT_NAME}
def atomic(p,text): p.parent.mkdir(parents=True,exist_ok=True); t=p.with_name(p.name+f'.tmp.{os.getpid()}'); t.write_text(text,encoding='utf-8'); return t
def build(paths,force):
 dest=output_paths(paths); existing=[p for p in dest.values() if p.exists()]
 if existing and not force: raise FileExistsError('Step 8 outputs already exist; use --force: '+', '.join(map(str,existing)))
 joined,prov=load_and_validate_inputs(paths); schema=structured_context_schema(); Draft202012Validator.check_schema(schema); validator=Draft202012Validator(schema); rows=[]; start=time.monotonic()
 for i,j in enumerate(joined,1):
  r=build_structured_context(j); validate_record_invariants(r); errors=list(validator.iter_errors(r))
  if errors: raise ValueError(f'{j.anchor_id} schema error: {errors[0].message}')
  rows.append(r)
  if i%250==0 or i==len(joined): print(f'[Step 8] {i}/{len(joined)}',flush=True)
 out=''.join(canonical_json(r)+'\n' for r in rows); schema_text=json.dumps(schema,indent=2,sort_keys=True)+'\n'; summary=summarize(rows); summary.update({"output_path":str(dest["output"]),"schema_path":str(dest["schema"]),"source_sha256":prov["source_sha256"],"elapsed_seconds":time.monotonic()-start})
 tmp={}
 try:
  tmp['output']=atomic(dest['output'],out); tmp['schema']=atomic(dest['schema'],schema_text); osh=sha256_file(tmp['output']); ssh=sha256_file(tmp['schema']); summary.update({"output_sha256":osh,"schema_sha256":ssh}); tmp['summary']=atomic(dest['summary'],json.dumps(summary,indent=2,sort_keys=True)+'\n'); contract={"producer_step":8,"record_count":len(rows),"output_path":str(dest['output']),"output_sha256":osh,"schema_path":str(dest['schema']),"schema_sha256":ssh,"summary_path":str(dest['summary']),"source_sha256":prov['source_sha256'],"keyframe_contract":prov['keyframe_contract'],"future_actor_data_used":False,"future_ego_data_used":True,"meta_action_used_as_supervision":True}; tmp['contract']=atomic(dest['contract'],json.dumps(contract,indent=2,sort_keys=True)+'\n')
  for k in ('output','schema','summary','contract'): os.replace(tmp[k],dest[k])
 except BaseException:
  for p in tmp.values(): p.unlink(missing_ok=True)
  raise
 return {"destinations":dest,"summary":summary,"contract":contract}
def main():
 p=argparse.ArgumentParser(); p.add_argument('--data-root',type=Path); p.add_argument('--force',action='store_true'); a=p.parse_args(); paths=Step8Paths.from_data_root(a.data_root)
 try:r=build(paths,force=a.force)
 except FileExistsError as e: print(f'ERROR: {e}',file=sys.stderr); return 2
 print('Step 8 Structured Context export'); print('records:',r['summary']['record_count']); print('quality:',r['summary']['quality_status_counts']); [print(k+':',v) for k,v in r['destinations'].items()]; print('PASS: Step 8 built and validated.'); return 0
if __name__=='__main__': raise SystemExit(main())
