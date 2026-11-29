from __future__ import annotations
import argparse,json
from src.common import config,write_json
from src.embeddings import E5Embedding
from src.retrieval import build_index
from src.generation import LocalLLM
from src.rag import RAG

def main():
    p=argparse.ArgumentParser(description='Локальный RAG-ассистент МГТУ')
    sub=p.add_subparsers(dest='command',required=True)
    i=sub.add_parser('index');i.add_argument('--size',type=int,choices=[128,256,384],default=256);i.add_argument('--force',action='store_true')
    a=sub.add_parser('ask');a.add_argument('question');a.add_argument('--config',default='final');a.add_argument('--json',action='store_true');a.add_argument('--output')
    sub.add_parser('chat').add_argument('--config',default='final')
    args=p.parse_args();embedder=E5Embedding()
    if args.command=='index':
        store=build_index(embedder,args.size,args.force);print(json.dumps(store.manifest,ensure_ascii=False,indent=2));return
    with LocalLLM() as llm:
        rag=RAG(args.config,embedder=embedder,llm=llm)
        while True:
            question=args.question if args.command=='ask' else input('Вопрос (выход — /exit): ').strip()
            if question=='/exit':break
            if not question:continue
            result=rag.ask(question)
            if getattr(args,'output',None):write_json(args.output,result)
            if getattr(args,'json',False):print(json.dumps(result,ensure_ascii=False,indent=2))
            else:
                print(result['answer']);print('\nНайденные источники:')
                for s in result['sources']:print(f"[{s['id']}] {s['title']}: {s['url']}")
                if result['invalid_citations']:print('Внимание: модель указала неизвестные номера источников.')
            if args.command=='ask':break

if __name__=='__main__':main()
