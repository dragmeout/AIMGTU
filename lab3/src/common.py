from __future__ import annotations
import hashlib,json,os
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/'data'
MODEL_DIR=Path(os.environ.get('AIMGTU_MODEL_DIR',ROOT/'models')).resolve()
RUNTIME_DIR=Path(os.environ.get('AIMGTU_RUNTIME_DIR',ROOT/'runtime')).resolve()

def read_json(path):return json.loads(Path(path).read_text(encoding='utf-8'))
def read_jsonl(path):return [json.loads(s) for s in Path(path).read_text(encoding='utf-8').splitlines() if s.strip()]
def write_json(path,obj):
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def write_jsonl(path,items):
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True);p.write_text(''.join(json.dumps(x,ensure_ascii=False,sort_keys=True)+'\n' for x in items),encoding='utf-8')
def file_sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        while block:=f.read(1024*1024):h.update(block)
    return h.hexdigest()

def config(name='baseline'):
    path=Path(name)
    if not path.is_file():path=ROOT/'config'/f'{name}.json'
    c=read_json(path)
    if c['chunk_tokens'] not in (128,256,384):raise ValueError('chunk_tokens must be 128, 256 or 384')
    if not 1<=c['top_k']<=8:raise ValueError('top_k outside 1..8')
    if c['prompt_mode'] not in ('basic','grounded'):raise ValueError('Unknown prompt mode')
    return c
