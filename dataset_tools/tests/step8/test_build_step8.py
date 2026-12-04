
from jsonschema import Draft202012Validator
from step8.build_step8 import structured_context_schema,output_paths,validate_record_invariants
from step8.contract import Step8Paths
def paths(root):
 a=root/'annotations'; return Step8Paths(root,a/'keyframes.jsonl',a/'meta_actions.jsonl',a/'navigation.jsonl',a/'scene_facts.jsonl',root/'manifests/keyframe_contract.json')
def test_schema_valid(): Draft202012Validator.check_schema(structured_context_schema())
def test_paths(tmp_path):
 p=output_paths(paths(tmp_path)); assert p['output'].name=='structured_context.jsonl'; assert p['schema'].name=='structured_context_schema.json'; assert p['summary'].name=='step8_structured_context_summary.json'; assert p['contract'].name=='structured_context_contract.json'
