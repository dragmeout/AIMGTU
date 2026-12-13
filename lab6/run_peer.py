"""Evaluate the external CLI's retrieval and prompt with Ollama or GigaChat."""
import argparse
import hashlib
import getpass
import importlib.metadata
import json
import os
import ssl
from pathlib import Path
import subprocess
import sys
import time
from datetime import datetime
from types import SimpleNamespace
import urllib.request
import urllib.error
from urllib.parse import unquote, urlsplit
from uuid import uuid4
from unittest.mock import patch
from collections import Counter
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'assistant'))
from tools.nosov_benchmark import CASES, check
from score import CATEGORIES, grade


class LocalChat:
    """Replace the GigaChat transport while using the original generator's prompt."""

    def __init__(self, base, model):
        self.base = base
        self.model = model
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.complete))
        self.raw = {}
        self.prompt = ''

    def request(self, path, body=None):
        data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        req = urllib.request.Request(self.base+path, data=data, headers={'Content-Type':'application/json'})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=150) as resp:
            return json.load(resp)

    def complete(self, *, model, messages, temperature):
        self.prompt = messages[0]['content']
        self.raw = self.request('/api/chat', {
            'model':self.model, 'messages':messages, 'stream':False, 'think':False, 'keep_alive':-1,
            'options':{'num_ctx':8192,'num_predict':640,'temperature':temperature,'seed':20261213},
        })
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=self.raw['message']['content']))])


class GigaChat:
    """Official OAuth and chat endpoints. Keep credentials in memory."""

    def __init__(self, credential, ca_file=None):
        self.credential = credential
        self.model = 'GigaChat-2'
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.complete))
        self.raw = {}
        self.prompt = ''
        self.token = ''
        self.token_deadline = 0.0
        self.usage = Counter()
        self.tls = ssl.create_default_context()
        if ca_file:
            self.tls.load_verify_locations(cafile=ca_file)

    def request(self, url, data=None, headers=None):
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None

        request = urllib.request.Request(url, data=data, headers={'Accept':'application/json', **(headers or {})})
        opener = urllib.request.build_opener(
            NoRedirect(),urllib.request.ProxyHandler({}),urllib.request.HTTPSHandler(context=self.tls))
        with opener.open(request,timeout=40) as response:
            return json.load(response)

    def authorize(self):
        if time.monotonic() >= self.token_deadline:
            result = self.request('https://ngw.devices.sberbank.ru:9443/api/v2/oauth', b'scope=GIGACHAT_API_PERS', {
                'Content-Type':'application/x-www-form-urlencoded',
                'RqUID':str(uuid4()),'Authorization':'Basic '+self.credential,
            })
            self.token=result['access_token']
            self.token_deadline=time.monotonic()+1680
        return {'Authorization':'Bearer '+self.token}

    def models(self):
        result = self.request('https://api.giga.chat/v1/models',headers=self.authorize())
        return [model['id'] for model in result['data']]

    def complete(self, *, model, messages, temperature):
        self.prompt = messages[0]['content']
        body = json.dumps({'model':model,'messages':messages,'temperature':temperature,
                           'stream':False},ensure_ascii=False).encode()
        for attempt in range(5):
            try:
                result = self.request('https://api.giga.chat/v1/chat/completions',body,{
                    **self.authorize(),'Content-Type':'application/json',
                })
                break
            except urllib.error.HTTPError as error:
                if error.code not in (429, 503) or attempt == 4:
                    raise
                time.sleep(2**(attempt+1))
        choice = result['choices'][0]
        usage = {k:v for k,v in result.get('usage',{}).items() if isinstance(v,int)}
        self.usage.update(usage)
        self.raw = {'eval_count':usage.get('completion_tokens',0),'done_reason':choice.get('finish_reason'),
                    'provider_model':result.get('model',model),'usage':usage}
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=choice['message']['content']))])


def record_step(pipeline, adapter, question, source_store):
    start = time.perf_counter()
    adapter.raw = {}
    try:
        result = pipeline.ask(question, top_k=4)
        answer = result['answer']
        chunk_ids = []
        for chunk in result['chunks']:
            chunk_id = chunk['metadata']['chunk_id']
            source_store.setdefault(chunk_id,chunk)
            chunk_ids.append(chunk_id)
        visible = answer
        if not any(marker in answer.lower() for marker in ('не знаю','нет информации','не могу')):
            labels = [source_store[i]['metadata'] for i in chunk_ids]
            visible += '\n\n--- ИСТОЧНИКИ ---\n' + '\n'.join(
                f"{n}. {s.get('document_title','Неизвестно')} ({s.get('document_id','')})"
                for n,s in enumerate(labels,1))
        return {'question':question,'answer':answer,'cli_answer':visible,'chunk_ids':chunk_ids,
                'seconds':round(time.perf_counter()-start,3),'tokens':adapter.raw.get('eval_count',0),
                'done_reason':adapter.raw.get('done_reason'),
                **{key:adapter.raw[key] for key in ('provider_model','usage') if key in adapter.raw}}
    except Exception as exc:
        return {'question':question,'error':f'{type(exc).__name__}: {exc}','answer':'','cli_answer':'','chunk_ids':[],
                'seconds':round(time.perf_counter()-start,3),'tokens':0}


def save(path, report):
    path.parent.mkdir(parents=True,exist_ok=True)
    part = path.with_suffix('.partial')
    part.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    part.replace(path)


def summarize(rows):
    steps = [step for row in rows for step in row['steps']]
    categories = {}
    for row in rows:
        group = categories.setdefault(row['group'], {'count':0,'passed':0,'without_source_format':0})
        group['count'] += 1
        group['passed'] += row['pass']
        group['without_source_format'] += all(
            not (set(step['errors']) - {'source','citation'}) for step in row['steps'])
    comparable = [row for row in rows if not row.get('history_fixture')]
    return {
        'categories':categories,
        'scenarios':len(rows),'passed':sum(row['pass'] for row in rows),
        'comparable_scenarios':len(comparable),'comparable_passed':sum(row['pass'] for row in comparable),
        'without_source_format':sum(c['without_source_format'] for c in categories.values()),
        'steps':len(steps),'failed_requests':sum(bool(s.get('error')) for s in steps),
        'median_seconds':round(median(step['seconds'] for step in steps),3),
        'error_flags':dict(Counter(error for step in steps for error in step['errors'])),
    }


def summarize_lab5(rows, sources, cases):
    def normalized_url(url):
        parsed = urlsplit(url)
        return (parsed.netloc.lower().removeprefix('www.'), unquote(parsed.path).rstrip('/'), parsed.query)

    scored = []
    url_matches = []
    for row, case in zip(rows,cases,strict=True):
        assert row['id']==case['id']
        step = row['steps'][0]
        evidence = []
        for chunk_id in step['chunk_ids']:
            chunk = sources[chunk_id]
            meta = chunk['metadata']
            evidence.append({'path':meta['document_id'],'url':meta.get('source',''),
                             'heading':meta['document_title'],'text':chunk['text']})
        if case['category'] in ('ordinary','complex'):
            expected = {normalized_url(s['url']) for s in case['source'] if s.get('url')}
            if expected:
                match = bool(expected & {normalized_url(s['url']) for s in evidence if s['url']})
                url_matches.append(match)
                row['gold_url_in_top4'] = match
        evidence.extend(source for source in case['source'] if source.get('text'))
        run = {'system_answer':step['answer'],'evidence':evidence,'error':step.get('error'),
               'done_reason':step.get('done_reason'),'seconds':step['seconds']}
        result = grade(case,run)
        row['grade'] = {key:result[key] for key in ('correctness','relevance','hallucination','abstention',
                                                  'critical_type','error_type','comments')}
        scored.append(result)
    categories = {}
    for category in CATEGORIES:
        group = [r for r in scored if r['category']==category]
        categories[category] = {'count':len(group),'correct':sum(r['correctness'] for r in group),
                                'relevant':sum(r['relevance'] for r in group),
                                'hallucination_flags':sum(r['hallucination'] for r in group)}
    return {
        'categories':categories,'correct':sum(r['correctness'] for r in scored),
        'relevant':sum(r['relevance'] for r in scored),
        'abstention':sum(bool(r['abstention']) for r in scored),
        'hallucination_flags':sum(r['hallucination'] for r in scored),
        'gold_url_hit_at_4':{'matched':sum(url_matches),'count':len(url_matches)},
        'critical_flags':dict(Counter(r['critical_type'] for r in scored if r['critical_type'])),
        'failures':sum(bool(r['steps'][0].get('error')) for r in rows),
        'median_seconds':round(median(r['latency_s'] for r in scored),3),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--peer',type=Path,required=True,help='Separate checkout of the tested project')
    parser.add_argument('--deps',type=Path,required=True,help='Folder with external Python dependencies')
    parser.add_argument('--embedding-dir',type=Path,help='Local snapshot of intfloat/multilingual-e5-small')
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--suite',choices=('nosov','lab5'),default='nosov')
    parser.add_argument('--ollama',default='http://127.0.0.1:11441')
    parser.add_argument('--model',default='qwen3.5:9b')
    parser.add_argument('--gigachat',action='store_true',help='Use native GigaChat-2 via official OAuth')
    parser.add_argument('--ca-file',type=Path,help='Trusted CA bundle for the GigaChat API')
    parser.add_argument('--ids',nargs='+',help='Run only the listed case IDs')
    parser.add_argument('--resume',action='store_true',help='Keep successful rows in the selected output file')
    args=parser.parse_args()
    base=urlsplit(args.ollama)
    if base.scheme!='http' or base.hostname!='127.0.0.1' or base.username or base.path or base.query or base.fragment:
        parser.error('Ollama must be local and specified without a path.')
    peer=args.peer.resolve()
    out=args.out.resolve()
    embedding_dir=args.embedding_dir.resolve() if args.embedding_dir else None
    ca_file=args.ca_file.resolve() if args.ca_file else None
    sys.path[:0]=[str(peer),str(args.deps.resolve())]
    os.chdir(peer)
    # Prevent writes to the tracked bytecode included in the other repository.
    sys.dont_write_bytecode=True
    os.environ.setdefault('ANONYMIZED_TELEMETRY','False')
    os.environ.setdefault('TOKENIZERS_PARALLELISM','false')
    os.environ.setdefault('OMP_NUM_THREADS','4')
    os.environ.setdefault('MKL_NUM_THREADS','4')
    from src.rag import pipeline as project
    from src.generation.llm import LLMGenerator

    if args.gigachat:
        key=os.getenv('GIGACHAT_API_KEY') or getpass.getpass('Authorization key: ')
        adapter=GigaChat(key.strip(),ca_file)
        if adapter.model not in adapter.models():
            raise RuntimeError('Модель GigaChat-2 недоступна для этого аккаунта.')
        model_info={}
        settings={'temperature':0.1}
    else:
        adapter=LocalChat(args.ollama,args.model)
        model_info=next(m for m in adapter.request('/api/tags')['models'] if m['name']==args.model)
        settings={'num_ctx':8192,'num_predict':640,'temperature':0.1,'seed':20261213,'think':False}
    with (peer/'chroma_db/chroma.sqlite3').open('rb') as index:
        index_digest=hashlib.file_digest(index,'sha256').hexdigest()
    embedder=project.Embedder
    with patch.object(LLMGenerator,'__init__',return_value=None), patch.object(
            project,'Embedder',side_effect=lambda: embedder(str(embedding_dir)) if embedding_dir else embedder()):
        pipeline=project.RAGPipeline()
    pipeline.llm.model='GigaChat-2'
    pipeline.llm.client=adapter
    cases_path=CASES if args.suite=='nosov' else ROOT/'lab5/benchmark.json'
    cases=json.loads(cases_path.read_text(encoding='utf-8'))
    if args.ids:
        if set(args.ids) - {c['id'] for c in cases}:
            parser.error('Неизвестный идентификатор сценария.')
        cases=[c for c in cases if c['id'] in args.ids]
    rows=[]
    source_store={}
    report={'started':datetime.now().astimezone().isoformat(timespec='seconds'),
            'peer_commit':subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),
            'native_generator':'GigaChat-2',
            'generator':adapter.model, 'generator_digest':model_info.get('digest'),
            'embedding':'intfloat/multilingual-e5-small',
            'embedding_checkpoint':embedding_dir.name if embedding_dir else None,
            'top_k':4,'chunks':pipeline.vector_store.collection.count(),'index_sha256':index_digest,
            'dependencies':{name:importlib.metadata.version(name) for name in ('chromadb','torch','sentence-transformers','transformers')},
            'suite':args.suite,'cases_sha256':hashlib.sha256(cases_path.read_text(encoding='utf-8').encode()).hexdigest(),
            'settings':settings,
            'sources':source_store,'rows':rows}
    if not report['chunks']:
        raise RuntimeError('Empty vector collection. Check the original ChromaDB copy.')
    saved_rows = {}
    if args.resume and out.exists():
        old = json.loads(out.read_text(encoding='utf-8'))
        for field in ('peer_commit','generator','generator_digest','embedding_checkpoint',
                      'top_k','chunks','suite','cases_sha256','settings'):
            if old[field] != report[field]:
                raise ValueError(f'Cannot resume with different {field}.')
        report['started'] = old['started']
        report['index_sha256'] = old['index_sha256']
        report['system_prompt'] = old.get('system_prompt','')
        source_store.update(old['sources'])
        saved_rows = {row['id']:row for row in old['rows']
                      if not any(step.get('error') for step in row['steps'])}
        report['reused_successful_scenarios'] = len(saved_rows.keys() & {c['id'] for c in cases})
        if args.gigachat:
            adapter.usage.update(old.get('usage', {}))
            report['usage'] = dict(adapter.usage)
    for case in cases:
        if case['id'] in saved_rows:
            rows.append(saved_rows[case['id']])
            continue
        row={'id':case['id'],'group':case.get('group') or case['category'],'steps':[]}
        if args.suite=='nosov':
            if case.get('history'):
                row['history_fixture']='unsupported_by_cli'
            questions=case.get('turns',[])+[case['question']]
            expected=case.get('prior',[])+[case['expect']]
            for question, expectation in zip(questions,expected,strict=True):
                step=record_step(pipeline,adapter,question,source_store)
                step['expect']=expectation
                step['errors']=check(step['cli_answer'],expectation) if not step.get('error') else ['service']
                row['steps'].append(step)
            row['pass']=all(not step['errors'] for step in row['steps'])
        else:
            query=case['question']
            provided=[s for s in case.get('source',[]) if s.get('text')]
            if provided:
                query+='\n\nПриложенные материалы:\n'+'\n'.join(
                    f"{s['path']} ({s.get('status','')}): {s['text']}" for s in provided)
            row['steps'].append(record_step(pipeline,adapter,query,source_store))
        rows.append(row)
        report['system_prompt']=adapter.prompt
        if args.gigachat:
            report['usage']=dict(adapter.usage)
        print(row['id'],row.get('pass',not row['steps'][0].get('error')),
              [step.get('errors') or step.get('error') for step in row['steps']],flush=True)
        if args.resume:
            current = {**saved_rows, **{r['id']:r for r in rows}}
            save(out,{**report,'rows':[current[c['id']] for c in cases if c['id'] in current]})
        else:
            save(out,report)
    report['finished']=datetime.now().astimezone().isoformat(timespec='seconds')
    if args.suite=='nosov':
        report['summary']=summarize(rows)
    else:
        report['summary']=summarize_lab5(rows,source_store,cases)
    save(out,report)


if __name__=='__main__':
    main()
