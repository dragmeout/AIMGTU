"""One real query per new document; supplementary coverage, not tuning."""
from pathlib import Path
import sys,time
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from src.common import DATA,read_jsonl,write_json,write_jsonl,config,file_sha
from src.embeddings import E5Embedding
from src.retrieval import build_index
from src.generation import LocalLLM
from src.rag import RAG

def main():
    questions=read_jsonl(DATA/'evaluation/new_documents.jsonl')
    documents={d['document_id']:d for d in read_jsonl(DATA/'documents/clean_documents.jsonl')}
    assert len(questions)==len({q['document_id'] for q in questions})==35
    assert len({q['question_id'] for q in questions})==35
    for q in questions:
        assert q['evidence'] in documents[q['document_id']]['text'],q['question_id']
        assert q['used_for_parameter_selection'] is False
    embedder=E5Embedding();cfg=config('final');store=build_index(embedder,cfg['chunk_tokens']);records=[]
    with LocalLLM() as llm:
        if llm.process is None:raise RuntimeError('Coverage run needs an idle local server port')
        rag=RAG(cfg,embedder,llm,store)
        for i,q in enumerate(questions,1):
            result=rag.ask(q['question'])
            result.update(question_id=q['question_id'],expected_document_id=q['document_id'],
                          expected_document_in_top_k=any(c['document_id']==q['document_id'] for c in result['retrieved_chunks']))
            records.append(result);write_jsonl(ROOT/'experiments/results/new_documents_responses.jsonl',records)
            print(f'NEW {i}/{len(questions)} {q["document_id"]}: {int(result["expected_document_in_top_k"])}',flush=True)
    summary={'questions':len(records),'new_documents':35,'target_document_in_top_k':sum(r['expected_document_in_top_k'] for r in records),
             'config':cfg,'used_for_parameter_selection':False,
             'corpus_sha256':file_sha(DATA/'documents/clean_documents.jsonl'),
             'questions_sha256':file_sha(DATA/'evaluation/new_documents.jsonl'),
             'script_sha256':file_sha(Path(__file__)),
             'limitation':'Target-document retrieval coverage on corpus-authored questions. Does not grade factual correctness of generated answers.'}
    write_json(ROOT/'experiments/results/new_documents_coverage.json',summary)
    print(summary,flush=True)
if __name__=='__main__':main()
