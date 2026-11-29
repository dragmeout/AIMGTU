from __future__ import annotations
import atexit,json,subprocess,time,urllib.request,urllib.error
import psutil
from pathlib import Path
from src.common import ROOT,MODEL_DIR,RUNTIME_DIR

class LocalLLM:
    def __init__(self,port=8765,threads=6):
        self.url=f'http://127.0.0.1:{port}';self.process=None;self.log=None
        try:
            props=self.request('/props')
            model=str(props.get('model_path',''))
            if 'qwen2.5-1.5b-instruct-q4_k_m.gguf' not in model:raise RuntimeError('Port used by a different model')
            return
        except (urllib.error.URLError,TimeoutError,ConnectionError):pass
        matches=list(RUNTIME_DIR.rglob('llama-server.exe'))+list(RUNTIME_DIR.rglob('llama-server'))
        if not matches:raise FileNotFoundError('llama-server not found. Run python scripts/download_assets.py')
        model=MODEL_DIR/'qwen/qwen2.5-1.5b-instruct-q4_k_m.gguf'
        if not model.exists():raise FileNotFoundError('Qwen model not found. Run python scripts/download_assets.py')
        log_path=ROOT/'logs/llama-server.log';log_path.parent.mkdir(exist_ok=True)
        self.log=log_path.open('a',encoding='utf-8')
        cmd=[str(matches[0]),'-m',str(model),'-c','4096','-np','1','-t',str(threads),'-tb',str(threads),'-ngl','0','-b','256','-ub','128','--host','127.0.0.1','--port',str(port)]
        self.process=subprocess.Popen(cmd,stdout=self.log,stderr=self.log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        atexit.register(self.close)
        for _ in range(120):
            if self.process.poll() is not None:raise RuntimeError(f'llama-server exited; see {log_path}')
            try:
                self.request('/health');return
            except (urllib.error.URLError,TimeoutError):time.sleep(.5)
        self.close();raise RuntimeError('llama-server startup timed out')

    def request(self,path,body=None,timeout=180):
        data=None if body is None else json.dumps(body,ensure_ascii=False).encode('utf-8')
        req=urllib.request.Request(self.url+path,data=data,headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(req,timeout=timeout) as r:return json.load(r)

    def count_messages(self,messages):
        prompt=self.request('/apply-template',{'messages':messages,'add_generation_prompt':True})['prompt']
        return len(self.request('/tokenize',{'content':prompt,'add_special':False})['tokens'])

    def generate(self,messages,max_tokens=128):
        start=time.perf_counter()
        response=self.request('/v1/chat/completions',{'model':'local-qwen','messages':messages,'temperature':0,
                             'top_p':1,'seed':42,'max_tokens':max_tokens,'cache_prompt':False})
        choice=response['choices'][0]
        return {'text':choice['message']['content'],'finish_reason':choice['finish_reason'],
                'usage':response.get('usage',{}),'seconds':time.perf_counter()-start,
                'timings':response.get('timings',{})}

    def close(self):
        if self.process is not None and self.process.poll() is None:
            try:
                children=psutil.Process(self.process.pid).children(recursive=True)
                for child in reversed(children):
                    try:child.terminate()
                    except psutil.NoSuchProcess:pass
                _,alive=psutil.wait_procs(children,timeout=3)
                for child in alive:
                    try:child.kill()
                    except psutil.NoSuchProcess:pass
            except psutil.NoSuchProcess:pass
            self.process.terminate()
            try:self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:self.process.kill();self.process.wait(timeout=5)
        if self.log is not None and not self.log.closed:self.log.close()
    def __enter__(self):return self
    def __exit__(self,*args):self.close()
