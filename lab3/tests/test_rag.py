from __future__ import annotations
import json,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock
import faiss
import numpy as np
from src.common import ROOT,DATA,read_json,read_jsonl,write_json,write_jsonl,file_sha
from src.retrieval.vector_store import VectorStore
from src.rag.pipeline import RAG

class RetrievalTests(unittest.TestCase):
    def test_faiss_roundtrip_and_corruption_detection(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp);v=np.eye(3,384,dtype=np.float32)
            index=faiss.IndexFlatIP(384);index.add(v);faiss.write_index(index,str(path/'vectors.faiss'))
            write_jsonl(path/'chunks.jsonl',[{'chunk_id':str(i),'text':str(i)} for i in range(3)])
            write_json(path/'manifest.json',{'index_sha256':file_sha(path/'vectors.faiss'),'chunks_sha256':file_sha(path/'chunks.jsonl')})
            store=VectorStore(path);hits=store.search(v[1],2)
            self.assertEqual(hits[0]['chunk_id'],'1');self.assertAlmostEqual(hits[0]['score'],1)
            with (path/'vectors.faiss').open('ab') as f:f.write(b'corrupt')
            with self.assertRaises(ValueError):VectorStore(path)

    def test_three_indices_cover_the_original_text(self):
        docs={d['document_id']:d for d in read_jsonl(DATA/'documents/clean_documents.jsonl')}
        for size in [128,256,384]:
            store=VectorStore(DATA/f'indices/e5_{size}')
            self.assertEqual(store.manifest['corpus_sha256'],file_sha(DATA/'documents/clean_documents.jsonl'))
            ids=set()
            for c in store.chunks:
                self.assertNotIn(c['chunk_id'],ids);ids.add(c['chunk_id'])
                self.assertLessEqual(c['chunk_tokens'],size)
                self.assertEqual(c['text'],docs[c['document_id']]['text'][c['start_char']:c['end_char']])
            for id,doc in docs.items():
                cover=bytearray(len(doc['text']))
                for c in store.chunks:
                    if c['document_id']==id:cover[c['start_char']:c['end_char']]=b'\1'*(c['end_char']-c['start_char'])
                self.assertTrue(all(ch.isspace() or cover[i] for i,ch in enumerate(doc['text'])),(size,id))

class PipelineTests(unittest.TestCase):
    def make_rag(self,text='Подтверждение [S1]',budget_counts=None):
        chunks=[{'chunk_id':f'c{i}','document_id':f'd{i}','document_title':f'D{i}','text':'Fact',
                 'source':'https://www.magtu.ru/','pages':[1],'score':1-i/10,'validity_status':'snapshot'} for i in [1,2]]
        store=Mock();store.search.return_value=chunks
        embedder=Mock();embedder.encode.return_value=np.ones((1,384),dtype=np.float32)
        llm=Mock();llm.count_messages.side_effect=budget_counts if budget_counts else lambda _:100
        llm.generate.return_value={'text':text,'usage':{},'finish_reason':'stop','seconds':.01}
        return RAG({'name':'test','chunk_tokens':128,'top_k':2,'prompt_mode':'basic','max_output_tokens':128},embedder,llm,store),llm

    def test_unknown_citation_never_becomes_a_valid_source(self):
        rag,_=self.make_rag('Подтверждение [S9]')
        result=rag.ask('Вопрос')
        self.assertEqual(result['invalid_citations'],[9])
        self.assertTrue(all(not s['cited'] for s in result['sources']))
        self.assertTrue(all(s['id']!='S9' for s in result['sources']))

    def test_valid_source_maps_to_retrieved_document(self):
        rag,_=self.make_rag();r=rag.ask('Вопрос')
        self.assertEqual(r['sources'][0]['document_id'],'d1')
        self.assertTrue(r['sources'][0]['cited']);self.assertFalse(r['sources'][1]['cited'])

    def test_budget_drops_a_whole_fragment_and_reports_it(self):
        rag,_=self.make_rag(budget_counts=[5000,100])
        r=rag.ask('Вопрос');self.assertEqual(r['context_dropped_chunks'],1)
        self.assertEqual(r['used_chunk_ids'],['c1'])
        self.assertEqual(len(r['sources']),1)

    def test_impossible_budget_does_not_call_generator(self):
        rag,llm=self.make_rag(budget_counts=[5000,5000])
        with self.assertRaises(ValueError):rag.ask('Вопрос')
        llm.generate.assert_not_called()

    def test_empty_or_excessive_question_is_rejected(self):
        rag,llm=self.make_rag()
        for q in ['', ' ', 'а'*1501]:
            with self.assertRaises(ValueError):rag.ask(q)
        llm.generate.assert_not_called()

class EvaluationTests(unittest.TestCase):
    def test_fixed_splits_do_not_overlap(self):
        dev=read_jsonl(DATA/'evaluation/dev.jsonl');test=read_jsonl(DATA/'evaluation/test.jsonl')
        self.assertEqual(len(dev),20);self.assertEqual(len(test),16)
        self.assertFalse({q['question_id'] for q in dev}&{q['question_id'] for q in test})
        self.assertTrue(all(q['required_patterns'] for q in dev+test))

    def test_evidence_coverage_handles_spanning_fragments(self):
        import sys
        sys.path.insert(0,str(ROOT/'scripts'))
        from run_experiments import covered,evidence_spans
        doc={'text':'Начало важного правила и его продолжение.'}
        q={'question_id':'t','evidence':['важного правила и его продолжение']}
        spans=evidence_spans(q,doc)
        self.assertTrue(covered(spans,[{'start_char':0,'end_char':25},{'start_char':20,'end_char':len(doc['text'])}],doc))
        self.assertFalse(covered(spans,[{'start_char':0,'end_char':15}],doc))

if __name__=='__main__':unittest.main()
