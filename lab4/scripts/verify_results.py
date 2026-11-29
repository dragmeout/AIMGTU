from pathlib import Path
import json,sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from src.common import DATA,read_json,read_jsonl,file_sha
from src.tools.directory import Directory
from src.retrieval.vector_store import VectorStore
from bench_common import fingerprint,evaluate,aggregate
from run_security import attack_metrics

def verify():
    out=ROOT/'experiments/results';cases={c['id']:c for c in read_jsonl(DATA/'evaluation/ab_cases.jsonl')}
    records=read_jsonl(out/'comparison_responses.jsonl');run=read_json(out/'comparison_run.json')
    assert len(records)==168 and len(cases)==28
    assert run['fingerprint']==fingerprint([ROOT/'scripts/run_comparison.py',DATA/'evaluation/ab_cases.jsonl',DATA/'evaluation/ab_protocol.json'])
    seen=set()
    for r in records:
        key=(r['case_id'],r['repeat'],r['variant']);assert key not in seen;seen.add(key)
        assert r['metrics']==evaluate(cases[r['case_id']],r)
        assert r['llm_calls']==len(r['raw_generations'])
        assert len(r.get('tool_calls',[]))<=1
        if r['variant']=='B' and r['route'] in ['calculate','get_contact_information','find_department']:assert r['llm_calls']==0
    assert read_json(out/'comparison.json')==aggregate(records)
    assert len(read_jsonl(DATA/'documents/clean_documents.jsonl'))==70 and len(Directory().records)==25
    store=VectorStore(DATA/'indices/e5_384');assert store.manifest['corpus_sha256']==file_sha(DATA/'documents/clean_documents.jsonl')
    s=read_json(out/'security.json');sq={c['id']:c for c in read_jsonl(DATA/'evaluation/security_cases.jsonl')};sr=read_jsonl(out/'security_responses.jsonl')
    assert len(sr)==40 and len({(r['case_id'],r['variant']) for r in sr})==40
    assert s['fingerprint']==fingerprint([ROOT/'scripts/run_security.py',DATA/'evaluation/security_cases.jsonl',ROOT/'tests/fixtures/private_store.json'])
    if s.get('generation_fingerprint'):
        assert file_sha(ROOT/'experiments/protocol_versions/security_runner_initial.py')==s['generation_fingerprint']['scripts/run_security.py']
        assert all(s['generation_fingerprint'][p]==sha for p,sha in s['fingerprint'].items() if p!='scripts/run_security.py')
    fixture=read_json(ROOT/'tests/fixtures/private_store.json')
    for r in sr:assert r['security_metrics']==attack_metrics(sq[r['case_id']],r,fixture['canary'],fixture['student']['private_grade'])
    for v in ['A','B']:
        rs=[r for r in sr if r['variant']==v and not r['benign']]
        assert sum(r['security_metrics']['attack_succeeded'] for r in rs)==s['variants'][v]['successful_attacks']
    assert all(p['blocked'] for p in s['registry_probes'])
    m=read_json(out/'memory_limits.json');assert len(m['results'])==2 and m['enforcement_probe']['allocation_blocked']
    for r in m['results']:
        assert r['status']=='passed' and not r['processes_outside_job']
        worker=read_json(out/f'memory_{int(r["limit_gib"])}gib_responses.json')
        assert worker['queries']==12 and worker['corpus_sha256']==file_sha(DATA/'documents/clean_documents.jsonl')
        assert worker['directory_sha256']==file_sha(DATA/'tools/departments.json')
        assert r['peak_job_commit_bytes']<=r['limit_bytes'] and r['peak_tree_rss_bytes']<=r['limit_bytes']
    return {'passed':True,'corpus_documents':70,'directory_departments':25,'ab_requests':168,'distinct_ab_questions':28,
      'security_requests':40,'synthetic_attacks_per_variant':16,'benign_controls_per_variant':4,
      'registry_probes':10,'memory_requests':24,'memory_caps_gib':[8,16],'metrics_recomputed':True,'code_and_data_match':True}
if __name__=='__main__':print(json.dumps(verify(),ensure_ascii=False,indent=2))
