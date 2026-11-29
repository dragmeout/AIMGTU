"""Same workload under 8 and 16 GiB job-wide commit caps; Windows only."""
from __future__ import annotations
import argparse,json,os,shutil,subprocess,sys,tempfile,time
from pathlib import Path
import psutil
from windows_job import MemoryJob
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from src.common import read_json,write_json,file_sha

def run_limited(command,limit_bytes,ready,log_path,env=None,timeout=900):
    with MemoryJob(limit_bytes) as job,log_path.open('w',encoding='utf-8') as log:
        proc=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=log,stderr=subprocess.STDOUT,env=env,
                              creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),text=True,encoding='utf-8')
        start=time.perf_counter();deadline=start+timeout;peak_rss=peak_commit=0;checked=set();outside=[]
        while not ready.exists():
            if proc.poll() is not None:raise RuntimeError(f'Worker exited before ready, see {log_path}')
            if time.perf_counter()>start+30:raise TimeoutError('Worker did not become ready')
            time.sleep(.05)
        # The venv launcher may already have spawned its interpreter. Both wait
        # at the handshake; assign the complete existing tree before any ML load.
        root=psutil.Process(proc.pid)
        try:
            tree=[root]+root.children(recursive=True)
            print('Assigning worker tree:',[(p.pid,p.name()) for p in tree],flush=True)
            for p in reversed(tree):job.assign(p.pid)
        except Exception:
            proc.stdin.close()
            try:proc.wait(timeout=5)
            except subprocess.TimeoutExpired:proc.terminate();proc.wait(timeout=5)
            raise
        effective=job.info()['limit_bytes']
        if effective!=limit_bytes:raise RuntimeError('Kernel did not apply the requested cap')
        proc.stdin.write('GO\n');proc.stdin.flush();proc.stdin.close()
        while True:
            info=job.info();peak_commit=max(peak_commit,info['peak_job_commit_bytes'])
            try:
                tree=[root]+root.children(recursive=True)
                rss=0
                for p in tree:
                    try:
                        rss+=p.memory_info().rss
                        if p.pid not in checked:
                            if not job.contains(p.pid):outside.append(p.pid)
                            checked.add(p.pid)
                    except psutil.NoSuchProcess:pass
                peak_rss=max(peak_rss,rss)
            except psutil.NoSuchProcess:pass
            if proc.poll() is not None:break
            if time.perf_counter()>deadline:
                proc.terminate();raise TimeoutError('Memory workload exceeded timeout')
            time.sleep(.05)
        return {'exit_code':proc.returncode,'limit_bytes':effective,'limit_gib':effective/1024**3,
                'peak_job_commit_bytes':peak_commit,'peak_job_commit_gib':round(peak_commit/1024**3,3),
                'peak_tree_rss_bytes':peak_rss,'peak_tree_rss_gib':round(peak_rss/1024**3,3),
                'checked_processes':len(checked),'processes_outside_job':outside,'elapsed_seconds':round(time.perf_counter()-start,3)}

def enforcement_probe():
    with tempfile.TemporaryDirectory(prefix='job_probe_') as td:
        p=Path(td);ready=p/'ready';worker=p/'probe.py'
        worker.write_text("from pathlib import Path\nimport sys\nPath(sys.argv[1]).write_text('ready')\nassert sys.stdin.readline().strip()=='GO'\ntry:\n data=bytearray(256*1024*1024)\nexcept MemoryError:\n print('EXPECTED_MEMORY_ERROR',flush=True)\n sys.exit(23)\nsys.exit(0)\n",encoding='utf-8')
        result=run_limited([sys.executable,str(worker),str(ready)],64*1024**2,ready,p/'probe.log')
        result['allocation_blocked']=result['exit_code']==23 and 'EXPECTED_MEMORY_ERROR' in (p/'probe.log').read_text(encoding='utf-8')
        assert result['allocation_blocked'],result
        return result

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--limits',type=int,nargs='+',default=[8,16]);parser.add_argument('--probe-only',action='store_true');args=parser.parse_args()
    out=ROOT/'experiments/results';out.mkdir(exist_ok=True,parents=True)
    probe=enforcement_probe();print('Limit enforcement probe: passed',flush=True)
    if args.probe_only:print(json.dumps(probe,indent=2));return
    results=[]
    for limit in args.limits:
        if limit not in [8,16]:raise ValueError('This protocol tests 8 and 16 GiB')
        with tempfile.TemporaryDirectory(prefix=f'memory_{limit}_') as temp:
            scratch=Path(temp)/'AIMGTU-lab3';scratch.mkdir()
            shutil.copytree(ROOT/'src',scratch/'src',ignore=shutil.ignore_patterns('__pycache__'))
            shutil.copytree(ROOT/'config',scratch/'config')
            (scratch/'scripts').mkdir();(scratch/'data/documents').mkdir(parents=True)
            shutil.copytree(ROOT/'data/evaluation',scratch/'data/evaluation')
            shutil.copy2(ROOT/'data/documents/clean_documents.jsonl',scratch/'data/documents/clean_documents.jsonl')
            for name in ['memory_worker.py','run_experiments.py']:shutil.copy2(ROOT/'scripts'/name,scratch/'scripts'/name)
            env=os.environ.copy();env['AIMGTU_MODEL_DIR']=str(Path(env.get('AIMGTU_MODEL_DIR',ROOT/'models')).resolve());env['AIMGTU_RUNTIME_DIR']=str(Path(env.get('AIMGTU_RUNTIME_DIR',ROOT/'runtime')).resolve())
            ready=Path(temp)/'ready';worker_result=out/f'memory_{limit}gib_responses.json'
            print(f'START {limit} GiB: cold indices + all 16 test questions',flush=True)
            r=run_limited([sys.executable,str(scratch/'scripts/memory_worker.py'),'--ready',str(ready),'--output',str(worker_result)],limit*1024**3,ready,out/f'memory_{limit}gib.log',env)
            worker=read_json(worker_result) if worker_result.exists() else {'status':'failed','error':'Worker did not produce a result'}
            r.update(status='passed' if r['exit_code']==0 and worker['status']=='passed' and not r['processes_outside_job'] else 'failed',workload=worker.get('summary'),index_stages=worker.get('stages'),error=worker.get('error'))
            results.append(r);write_json(out/'memory_limits.json',{'enforcement_probe':probe,'results':results,'mechanism':'Windows JOB_OBJECT_LIMIT_JOB_MEMORY: job-wide committed memory; not physical RAM emulation','workload':'Build all three indices in an isolated temporary project, then final config on the same 16 test cases. No selection or retuning.','host_physical_ram_bytes':psutil.virtual_memory().total,'worker_script_sha256':file_sha(ROOT/'scripts/memory_worker.py'),'corpus_sha256':file_sha(ROOT/'data/documents/clean_documents.jsonl'),'final_config':read_json(ROOT/'config/final.json')})
            print(json.dumps(r,ensure_ascii=False),flush=True)
    if any(r['status']!='passed' for r in results):raise SystemExit(1)
if __name__=='__main__':main()
