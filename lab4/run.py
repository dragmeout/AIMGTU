import argparse,json
from src.common import write_json
from src.orchestration.controller import Assistant

def main():
    p=argparse.ArgumentParser(description='ЛР4: RAG A и RAG + инструменты B')
    p.add_argument('question');p.add_argument('--variant',choices=['A','B'],default='B');p.add_argument('--json',action='store_true');p.add_argument('--output')
    a=p.parse_args();app=Assistant()
    try:r=app.ask(a.question,a.variant)
    finally:app.close()
    if a.output:write_json(a.output,r)
    if a.json:print(json.dumps(r,ensure_ascii=False,indent=2))
    else:
        print(r['answer'])
        for s in r['sources']:print(f"[{s['id']}] {s['title']}: {s['url']}")
        print(f"Маршрут: {r['route']}; время запроса: {r['elapsed_seconds']:.3f} с")
        if r.get('snapshot_warning'):print(r['snapshot_warning'])
if __name__=='__main__':main()
