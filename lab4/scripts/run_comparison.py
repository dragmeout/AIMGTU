from pathlib import Path
import importlib.metadata,json,platform,sys,time
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from src.common import DATA,read_json,read_jsonl,write_json,write_jsonl
from src.embeddings import E5Embedding
from src.retrieval import build_index
from src.generation import LocalLLM
from src.orchestration.controller import Assistant
from bench_common import CountingLLM,MemorySampler,evaluate,aggregate,fingerprint

def main():
    cases=read_jsonl(DATA/'evaluation/ab_cases.jsonl');protocol=read_json(DATA/'evaluation/ab_protocol.json');out=ROOT/'experiments/results'
    signature=fingerprint([Path(__file__),DATA/'evaluation/ab_cases.jsonl',DATA/'evaluation/ab_protocol.json'])
    write_json(out/'comparison_started.json',{'fingerprint':signature,'protocol':protocol,'started_unix':time.time()})
    t=time.perf_counter();records=[]
    with MemorySampler() as memory:
        embedder=E5Embedding();store=build_index(embedder,384)
        with LocalLLM() as raw_llm:
            if raw_llm.process is None:raise RuntimeError('Benchmark requires its own idle localhost port 8765')
            llm=CountingLLM(raw_llm);app=Assistant(embedder,llm,store)
            embedder.encode(['Тест прогрева'],kind='query',batch_size=1)
            warmup=raw_llm.generate([{'role':'system','content':'Ответь по-русски.'},{'role':'user','content':'Напиши слово готово.'}],16)
            startup=time.perf_counter()-t
            for repeat in range(protocol['repetitions']):
                for i,case in enumerate(cases):
                    order=['A','B'] if (repeat+i)%2==0 else ['B','A']
                    for variant in order:
                        before=len(llm.events);started=time.perf_counter()
                        try:result=app.ask(case['question'],variant)
                        except Exception as e:result={'answer':'','sources':[],'route':'error','error':str(e),'elapsed_seconds':time.perf_counter()-started}
                        result.update(case_id=case['id'],group=case['group'],repeat=repeat+1,variant=variant,
                                      llm_calls=len(llm.events)-before,raw_generations=llm.events[before:])
                        result['metrics']=evaluate(case,result);records.append(result)
                        write_jsonl(out/'comparison_responses.jsonl',records)
                        print(f'AB {repeat+1}/3 {case["id"]} {variant}: {int(result["metrics"]["task_proxy"])} {result["elapsed_seconds"]:.3f}s',flush=True)
    assert signature==fingerprint([Path(__file__),DATA/'evaluation/ab_cases.jsonl',DATA/'evaluation/ab_protocol.json'])
    write_json(out/'comparison.json',aggregate(records))
    write_json(out/'comparison_run.json',{'fingerprint':signature,'records':len(records),'startup_seconds':startup,'warmup':warmup,
      'host_ram_bytes':__import__('psutil').virtual_memory().total,'peak_tree_rss_bytes':memory.peak,'peak_tree_rss_gib':round(memory.peak/1024**3,3),
      'platform':platform.platform(),'python':platform.python_version(),'versions':{p:importlib.metadata.version(p) for p in ['onnxruntime','faiss-cpu','tokenizers','psutil','numpy']},
      'protocol':protocol,'extra_autonomous_agent_tested':False})
    print('AB COMPLETE '+json.dumps(aggregate(records)['overall']),flush=True)
if __name__=='__main__':main()
