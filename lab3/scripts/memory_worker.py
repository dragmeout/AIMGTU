"""Runs only after the parent has assigned all existing worker processes to a job."""
from pathlib import Path
import argparse,json,sys,time,traceback

parser=argparse.ArgumentParser();parser.add_argument('--ready',required=True);parser.add_argument('--output',required=True);args=parser.parse_args()
Path(args.ready).write_text('ready',encoding='utf-8')
if sys.stdin.readline().strip()!='GO':raise SystemExit('Missing memory-limit handshake')
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from src.common import DATA,config,read_jsonl,write_json,file_sha
from src.embeddings import E5Embedding
from src.retrieval import build_index
from src.generation import LocalLLM
from src.rag import RAG
from run_experiments import evaluate,summarize

started=time.perf_counter();records=[];stages=[]
try:
    embedder=E5Embedding();stores={}
    for size in [128,256,384]:
        t=time.perf_counter();stores[size]=build_index(embedder,size,force=True)
        stages.append({'stage':f'index_{size}','seconds':time.perf_counter()-t,'chunks':len(stores[size].chunks)})
        print(f'INDEX {size} complete',flush=True)
    cfg=config('final');questions=read_jsonl(DATA/'evaluation/test.jsonl')
    docs={d['document_id']:d for d in read_jsonl(DATA/'documents/clean_documents.jsonl')}
    with LocalLLM() as llm:
        if llm.process is None:raise RuntimeError('Memory test needs its own server; port 8765 is busy')
        rag=RAG(cfg,embedder=embedder,llm=llm,store=stores[cfg['chunk_tokens']])
        for i,q in enumerate(questions,1):
            result=rag.ask(q['question']);result.update(question_id=q['question_id'],expected_decision=q['expected_decision'])
            result['metrics']=evaluate(q,result,docs);records.append(result)
            print(f'ANSWER {i}/{len(questions)} {q["question_id"]}',flush=True)
    write_json(args.output,{'status':'passed','stages':stages,'summary':summarize(records),'responses':records,'seconds':time.perf_counter()-started,
                           'documents':len(docs),'corpus_sha256':file_sha(DATA/'documents/clean_documents.jsonl'),
                           'questions_sha256':file_sha(DATA/'evaluation/test.jsonl'),'final_config':cfg})
except Exception as error:
    write_json(args.output,{'status':'failed','error':str(error),'traceback':traceback.format_exc(),'stages':stages,'completed_answers':len(records),'seconds':time.perf_counter()-started})
    raise
