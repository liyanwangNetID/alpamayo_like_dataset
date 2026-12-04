
#!/usr/bin/env python3
from __future__ import annotations
import argparse,json,random
from pathlib import Path
from .contract import Step8Paths,load_and_validate_inputs
def main():
 p=argparse.ArgumentParser(); p.add_argument('--data-root',type=Path); p.add_argument('--anchor-id'); p.add_argument('--quality',choices=('usable','partial','unknown','excluded')); p.add_argument('--seed',type=int,default=0); a=p.parse_args(); paths=Step8Paths.from_data_root(a.data_root); formal=paths.data_root/'annotations/structured_context.jsonl'; rows=[json.loads(x) for x in formal.open() if x.strip()]; matches=[r for r in rows if (not a.anchor_id or r['anchor_id']==a.anchor_id) and (not a.quality or r['quality']['status']==a.quality)];
 if not matches: raise SystemExit('No matching Step 8 record')
 r=random.Random(a.seed).choice(matches); print(json.dumps(r,ensure_ascii=False,indent=2)); return 0
if __name__=='__main__': raise SystemExit(main())
