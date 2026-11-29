"""Verify stored artifacts and recompute metrics; no model downloads or LLM calls."""
from pathlib import Path
import sys,hashlib,json
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from src.common import DATA,read_json,read_jsonl,file_sha
from src.retrieval.vector_store import VectorStore
from run_experiments import evaluate,summarize

def verify():
    docs={d['document_id']:d for d in read_jsonl(DATA/'documents/clean_documents.jsonl')}
    assert len(docs)==70
    questions={s:{q['question_id']:q for q in read_jsonl(DATA/f'evaluation/{s}.jsonl')} for s in ['dev','test']}
    assert not set(questions['dev'])&set(questions['test'])
    out=ROOT/'experiments/results';records=read_jsonl(out/'responses.jsonl');run=read_json(out/'run.json')
    signature=hashlib.sha256(''.join(file_sha(p) for p in sorted((ROOT/'src').rglob('*.py'))).encode()+file_sha(ROOT/'scripts/run_experiments.py').encode()+file_sha(DATA/'evaluation/dev.jsonl').encode()+file_sha(DATA/'evaluation/test.jsonl').encode()+file_sha(DATA/'documents/clean_documents.jsonl').encode()).hexdigest()
    assert signature==run['run_signature'],'Code/data fingerprint differs from benchmark'
    keys=set()
    for record in records:
        key=(record['split'],record['variant'],record['question_id']);assert key not in keys;keys.add(key)
        q=questions[record['split']][record['question_id']]
        assert record['metrics']==evaluate(q,record,docs),key
        assert record['prompt_tokens']+record['config']['max_output_tokens']+32<=4096
        assert len(record['sources'])==len(record['used_chunk_ids'])
    assert len(records)==run['unique_generations']==152
    for i in [1,2,3]:
        e=read_json(out/f'experiment_{i:02d}.json')
        for v in e['variants']:
            rows=[r for r in records if r['split']=='dev' and r['variant']==v['variant']]
            assert len(rows)==20
            assert summarize(rows)=={k:v[k] for k in summarize(rows)}
    held=read_json(out/'heldout.json')
    for key in ['baseline','final']:
        v=held[key];rows=[r for r in records if r['split']=='test' and r['variant']==v['variant']]
        assert len(rows)==16
        assert summarize(rows)=={k:v[k] for k in summarize(rows)}
    selected=read_json(out/'selection.json');assert selected['test_used_for_selection'] is False
    assert read_json(ROOT/'config/final.json')==selected['config']
    indices={}
    for size in [128,256,384]:
        store=VectorStore(DATA/f'indices/e5_{size}')
        assert store.manifest['corpus_sha256']==file_sha(DATA/'documents/clean_documents.jsonl')
        assert store.manifest['chunker_sha256']==file_sha(ROOT/'src/retrieval/chunking.py')
        assert store.manifest['embedding_code_sha256']==file_sha(ROOT/'src/embeddings/e5.py')
        indices[str(size)]=len(store.chunks)
    return {'passed':True,'real_generations':len(records),'distinct_questions':36,'indices':indices,'metrics_recomputed':True,'benchmark_code_and_data_match':True}

if __name__=='__main__':print(json.dumps(verify(),ensure_ascii=False,indent=2))
