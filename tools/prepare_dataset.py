"""Prepare the three-file pinned development dataset using existing adapters; no execution."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
sys.path.insert(0,str(ROOT/'tools'))
from prepare_foundation import LEGACY_COMMIT, FIXTURES
from app.schemas import RunCreate
from app.pipeline.adapters import initial_cases, rule_contracts
from app.pipeline.contracts import ProtocolSpec, source_sha256
from app.pipeline.review import test_suite_sha256

SELECTED=tuple(FIXTURES)
RULE_IDS={f'R-{number:03d}' for number in range(1,7)}


def build_run_create(blobs: dict[str,bytes]) -> RunCreate:
    if set(blobs)!=set(SELECTED):
        raise ValueError('Exactly the three permitted source/rule/initial-test files are required')
    cobol=blobs['samples/loan_processing.cob'].decode('utf-8')
    rules=rule_contracts(json.loads(blobs['samples/business_rules.json']),cobol)
    if {rule.id for rule in rules}!=RULE_IDS:
        raise ValueError('Expected business rules R-001 through R-006')
    cases=initial_cases(json.loads(blobs['evaluation/initial_tests.json']))
    if any(set(case.rule_ids)-RULE_IDS for case in cases):
        raise ValueError('Initial tests reference unknown business rules')
    return RunCreate(name='Loan processing initial - df13c35',cobol_source=cobol,
                     python_source=None,business_rules=[r.model_dump(mode='json') for r in rules],
                     test_cases=cases)


def prepare_dataset(root: Path=ROOT, output: Path|None=None) -> dict:
    resolved=subprocess.run(['git','rev-parse',LEGACY_COMMIT+'^{commit}'],cwd=root,check=True,capture_output=True,text=True).stdout.strip()
    if resolved!=LEGACY_COMMIT or not resolved.startswith('df13c35'):
        raise ValueError('Dataset commit must be the reviewed full df13c35 revision')
    blobs={path:subprocess.run(['git','show',resolved+':'+path],cwd=root,check=True,capture_output=True).stdout for path in SELECTED}
    payload=build_run_create(blobs)
    encoded=(json.dumps(payload.model_dump(mode='json'),sort_keys=True,ensure_ascii=False,indent=2)+'\n').encode('utf-8')
    manifest={
        'dataset_commit':resolved,'selected_file_sha256':{path:hashlib.sha256(data).hexdigest() for path,data in blobs.items()},
        'source_sha256':source_sha256(payload.cobol_source),'source_lines':len(payload.cobol_source.splitlines()),
        'test_suite_sha256':test_suite_sha256(payload.test_cases),'run_create_sha256':hashlib.sha256(encoded).hexdigest(),
        'case_count':len(payload.test_cases),'case_ids':[c.id for c in payload.test_cases],
        'business_rule_ids':sorted(RULE_IDS),'case_kind':'normal_valid_business_domain',
        'invalid_record_rejection_cases_in_payload':0,'python_candidate_supplied':False,'expected_outputs_supplied':False,
        'adapter_protocol':ProtocolSpec().model_dump(mode='json'),
        'domain_limitations':['Adapters retain the frozen conservative balance ceiling 499999749.99.',
                              'Adapters retain ASCII alphanumeric/underscore/hyphen IDs of length 1..10.',
                              'Preterminated or multiline initial fixture entries are rejected; serializers support batches.'],
        'member2_reference_validation_reported':{'comparisons_passed':42,'independently_reproduced':False,
                                                 'classification':'reported reference validation, not VeriShift performance'},
        'independence':'Procedural three-file allowlist in a public repository; restricted assets remain accessible but uninspected.',
    }
    output=output or root/'.integration/dataset-df13c35'
    output.mkdir(parents=True,exist_ok=True)
    (output/'run_create.json').write_bytes(encoded)
    (output/'manifest.json').write_text(json.dumps(manifest,indent=2,sort_keys=True)+'\n',encoding='utf-8')
    return manifest


if __name__=='__main__':
    print(json.dumps(prepare_dataset(),indent=2,sort_keys=True))
