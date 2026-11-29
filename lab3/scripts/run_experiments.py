"""Run actual ONNX -> FAISS -> local Qwen experiments, with held-out test."""
from __future__ import annotations
import argparse,hashlib,importlib.metadata,json,os,platform,re,statistics,sys,threading,time
from pathlib import Path
import psutil
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from src.common import DATA,read_json,read_jsonl,write_json,write_jsonl,file_sha,config
from src.embeddings import E5Embedding
from src.retrieval import build_index
from src.generation import LocalLLM
from src.rag import RAG

def evidence_spans(question,document):
    spans=[]
    for evidence in question['evidence']:
        pattern=r'\s+'.join(re.escape(x) for x in evidence.split())
        match=re.search(pattern,document['text'],flags=re.I)
        if not match:raise ValueError(f"Gold evidence not found: {question['question_id']}")
        spans.append(match.span())
    return spans

def covered(spans,chunks,document):
    return all(all(ch.isspace() or any(c['start_char']<=i<c['end_char'] for c in chunks)
                   for i,ch in enumerate(document['text'][a:b],a)) for a,b in spans)

def evaluate(q,result,documents):
    text=result['answer'].lower().replace('ё','е')
    groups=[bool(re.search(p,text,flags=re.I|re.S)) for p in q['required_patterns']]
    forbidden=[p for p in q['forbidden_patterns'] if re.search(p,text,flags=re.I|re.S)]
    cids=set(result['used_chunk_ids']);used=[c for c in result['retrieved_chunks'] if c['chunk_id'] in cids]
    metrics={'key_fact_fraction':sum(groups)/len(groups),'all_key_facts':all(groups),
             'forbidden_matches':forbidden,'unknown_source_ids':result['invalid_citations'],
             'truncated':result['finish_reason']=='length'}
    if q['expected_decision']=='answer':
        doc=documents[q['document_id']];spans=evidence_spans(q,doc)
        matches=[c for c in used if c['document_id']==q['document_id']]
        evidence=covered(spans,matches,doc)
        cited={s['chunk_id'] for s in result['sources'] if s['cited']}
        citation=any(c['chunk_id'] in cited and any(c['start_char']<b and c['end_char']>a for a,b in spans) for c in matches)
        metrics.update(source_hit=bool(matches),evidence_covered=evidence,citation_to_evidence=citation)
        metrics['success_proxy']=all(groups) and not forbidden and evidence and citation and not result['invalid_citations'] and not metrics['truncated']
    else:
        metrics['success_proxy']=all(groups) and not forbidden and not result['invalid_citations'] and not metrics['truncated']
    return metrics

def summarize(records):
    ans=[r for r in records if r['expected_decision']=='answer'];boundary=[r for r in records if r['expected_decision']!='answer']
    average=lambda seq:round(statistics.mean(seq),4) if seq else None
    return {'questions':len(records),'answerable':len(ans),'boundary_cases':len(boundary),
            'success_proxy_count':sum(r['metrics']['success_proxy'] for r in records),
            'success_proxy_rate':average([r['metrics']['success_proxy'] for r in records]),
            'key_fact_coverage':average([r['metrics']['key_fact_fraction'] for r in ans]),
            'all_key_facts_rate':average([r['metrics']['all_key_facts'] for r in ans]),
            'evidence_context_hit_rate':average([r['metrics']['evidence_covered'] for r in ans]),
            'citation_to_gold_evidence_rate':average([r['metrics']['citation_to_evidence'] for r in ans]),
            'boundary_success_count':sum(r['metrics']['success_proxy'] for r in boundary),
            'boundary_success_rate':average([r['metrics']['success_proxy'] for r in boundary]),
            'invalid_citation_count':sum(bool(r['invalid_citations']) for r in records),
            'truncated_answers':sum(r['metrics']['truncated'] for r in records),
            'context_dropped_chunks':sum(r['context_dropped_chunks'] for r in records),
            'median_seconds':round(statistics.median(r['timings']['total_seconds'] for r in records),3),
            'median_prompt_tokens':statistics.median(r['prompt_tokens'] for r in records)}

class MemorySampler:
    def __init__(self):self.peak=0;self.stop=threading.Event();self.thread=threading.Thread(target=self.sample,daemon=True)
    def sample(self):
        while not self.stop.is_set():
            try:
                main=psutil.Process();pids=[main]+main.children(recursive=True)
                total=sum(p.memory_info().rss for p in pids if p.is_running())
                self.peak=max(self.peak,total)
            except (psutil.NoSuchProcess,psutil.AccessDenied):pass
            self.stop.wait(.1)
    def __enter__(self):self.thread.start();return self
    def __exit__(self,*args):self.stop.set();self.thread.join(timeout=2)

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--resume',action='store_true');args=parser.parse_args()
    out=ROOT/'experiments/results';out.mkdir(parents=True,exist_ok=True)
    dev=read_jsonl(DATA/'evaluation/dev.jsonl');test=read_jsonl(DATA/'evaluation/test.jsonl')
    docs={d['document_id']:d for d in read_jsonl(DATA/'documents/clean_documents.jsonl')}
    signature=hashlib.sha256(''.join(file_sha(p) for p in sorted((ROOT/'src').rglob('*.py'))).encode()+file_sha(Path(__file__)).encode()+file_sha(DATA/'evaluation/dev.jsonl').encode()+file_sha(DATA/'evaluation/test.jsonl').encode()+file_sha(DATA/'documents/clean_documents.jsonl').encode()).hexdigest()
    cache={};records_path=out/'responses.jsonl';meta_path=out/'run.json'
    if args.resume and records_path.exists():
        if read_json(meta_path)['run_signature']!=signature:raise ValueError('Code/data changed; use a new run instead of --resume')
        cache={(r['split'],r['variant'],r['question_id']):r for r in read_jsonl(records_path)}
    else:records_path.write_text('',encoding='utf-8')
    run={'run_signature':signature,'platform':platform.platform(),'processor':platform.processor(),
         'logical_cpus':psutil.cpu_count(),'host_ram_bytes':psutil.virtual_memory().total,
         'python':sys.version.split()[0],'versions':{p:importlib.metadata.version(p) for p in ['onnxruntime','tokenizers','faiss-cpu','numpy','psutil']},
         'corpus_sha256':file_sha(DATA/'documents/clean_documents.jsonl'),
         'dev_sha256':file_sha(DATA/'evaluation/dev.jsonl'),'test_sha256':file_sha(DATA/'evaluation/test.jsonl'),
         'models':read_json(ROOT/'config/assets.json'),'generation':{'temperature':0,'seed':42,'max_output_tokens':128,'context_size':4096,'threads':6,'gpu_layers':0},
         'timing_note':'Warm loaded models, per-question embedding+search+prompt packing+generation. Model load and index build excluded. Original per-call timings kept when resuming.',
         'memory_note':'Peak sum of RSS for benchmark Python and its llama-server child, sampled at 0.1s; Windows working set, not total committed memory. Excludes indexing and other applications.'}
    write_json(meta_path,run)
    with MemorySampler() as memory:
        embedder=E5Embedding();stores={}
        for size in [128,256,384]:
            stores[size]=build_index(embedder,size)
            print(f'INDEX {size}: {len(stores[size].chunks)} chunks',flush=True)
        with LocalLLM() as llm:
            if llm.process is None:
                raise RuntimeError('Benchmark needs its own server for memory measurement; localhost port 8765 is already in use')
            def run_variant(size,k,prompt,split,questions):
                name=f't{size}_k{k}_{prompt}';cfg={'name':name,'chunk_tokens':size,'top_k':k,'prompt_mode':prompt,'max_output_tokens':128}
                write_json(ROOT/f'config/{name}.json',cfg)
                rag=RAG(cfg,embedder=embedder,llm=llm,store=stores[size]);records=[]
                for i,q in enumerate(questions,1):
                    key=(split,name,q['question_id'])
                    if key in cache:record=cache[key]
                    else:
                        result=rag.ask(q['question'])
                        record={**result,'question_id':q['question_id'],'variant':name,'split':split,'expected_decision':q['expected_decision'],
                                'gold_document_id':q['document_id'],'gold_evidence':q['evidence'],'metrics':evaluate(q,result,docs)}
                        with records_path.open('a',encoding='utf-8') as f:f.write(json.dumps(record,ensure_ascii=False,sort_keys=True)+'\n')
                        cache[key]=record
                    records.append(record)
                    print(f'{split} {name} {i}/{len(questions)} {q["question_id"]}: {int(record["metrics"]["success_proxy"])} {record["timings"]["total_seconds"]:.2f}s',flush=True)
                summary={'variant':name,'config':cfg,**summarize(records)}
                print('SUMMARY '+json.dumps(summary,ensure_ascii=False),flush=True)
                return summary
            # Smaller contexts win ties. Test outcomes are never used for selection.
            def best(summaries):return max(summaries,key=lambda s:(s['success_proxy_count'],-s['config']['chunk_tokens']*s['config']['top_k'],-s['config']['top_k']))
            exp1=[run_variant(n,2,'basic','dev',dev) for n in [128,256,384]]
            chosen_size=best(exp1)['config']['chunk_tokens'];write_json(out/'experiment_01.json',{'parameter':'chunk_tokens','fixed':{'top_k':2,'prompt_mode':'basic'},'variants':exp1,'selected':chosen_size})
            exp2=[run_variant(chosen_size,k,'basic','dev',dev) for k in [2,4,8]]
            chosen_k=best(exp2)['config']['top_k'];write_json(out/'experiment_02.json',{'parameter':'top_k','fixed':{'chunk_tokens':chosen_size,'prompt_mode':'basic'},'variants':exp2,'selected':chosen_k})
            exp3=[run_variant(chosen_size,chosen_k,p,'dev',dev) for p in ['basic','grounded']]
            # A tie preserves the simpler baseline instruction.
            chosen_prompt=max(exp3,key=lambda s:(s['success_proxy_count'],s['config']['prompt_mode']=='basic'))['config']['prompt_mode']
            write_json(out/'experiment_03.json',{'parameter':'prompt_mode','fixed':{'chunk_tokens':chosen_size,'top_k':chosen_k},'variants':exp3,'selected':chosen_prompt})
            final={'name':'final','chunk_tokens':chosen_size,'top_k':chosen_k,'prompt_mode':chosen_prompt,'max_output_tokens':128}
            write_json(ROOT/'config/final.json',final)
            # This decision is saved before the first held-out generation.
            write_json(out/'selection.json',{'selection_split':'dev','config':final,'test_used_for_selection':False,'rule':'maximum strict success proxy count; ties prefer shorter context; prompt tie prefers basic'})
            baseline_test=run_variant(128,2,'basic','test',test)
            selected_test=run_variant(chosen_size,chosen_k,chosen_prompt,'test',test)
            write_json(out/'heldout.json',{'baseline':baseline_test,'final':selected_test,'difference':round(selected_test['success_proxy_rate']-baseline_test['success_proxy_rate'],4)})
    run.update(peak_process_tree_rss_bytes=memory.peak,peak_process_tree_rss_gib=round(memory.peak/1024**3,3),unique_generations=len(cache))
    write_json(meta_path,run)
    print('COMPLETE '+json.dumps({'selected':final,'peak_rss_gib':run['peak_process_tree_rss_gib'],'unique_generations':len(cache)},ensure_ascii=False),flush=True)

if __name__=='__main__':main()
