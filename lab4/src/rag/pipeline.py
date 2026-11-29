from __future__ import annotations
import re,time
from src.common import config
from src.embeddings import E5Embedding
from src.retrieval import build_index
from src.generation import LocalLLM
from src.generation.prompts import messages

class RAG:
    def __init__(self,cfg='baseline',embedder=None,llm=None,store=None):
        self.cfg=config(cfg) if isinstance(cfg,str) else dict(cfg)
        self.embedder=embedder or E5Embedding()
        self.store=store or build_index(self.embedder,self.cfg['chunk_tokens'])
        self.llm=llm or LocalLLM()
    def ask(self,question,query_vector=None):
        if not isinstance(question,str) or not question.strip():raise ValueError('Question is empty')
        if len(question)>1500:raise ValueError('Question exceeds 1500 characters')
        started=time.perf_counter();t=time.perf_counter()
        vector=query_vector if query_vector is not None else self.embedder.encode([question],kind='query',batch_size=1)[0]
        embedding_seconds=time.perf_counter()-t;t=time.perf_counter()
        retrieved=self.store.search(vector,self.cfg['top_k'])
        search_seconds=time.perf_counter()-t
        used=list(retrieved);budget=4096-self.cfg['max_output_tokens']-32
        while used:
            msgs=messages(question,used,self.cfg['prompt_mode'])
            prompt_tokens=self.llm.count_messages(msgs)
            if prompt_tokens<=budget:break
            used.pop()
        if not used:raise ValueError('Context budget exceeded even with one fragment')
        generated=self.llm.generate(msgs,self.cfg['max_output_tokens'])
        raw_ids=[int(x) for x in re.findall(r'\[S(\d+)\]',generated['text'])]
        invalid=sorted({i for i in raw_ids if i<1 or i>len(used)})
        sources=[{'id':f'S{i}','chunk_id':c['chunk_id'],'document_id':c['document_id'],
                  'title':c['document_title'],'url':c['source'],'pages':c['pages'],'score':c['score'],
                  'date':c.get('date'),'version':c.get('document_version'),'cited':i in raw_ids} for i,c in enumerate(used,1)]
        return {'question':question,'answer':generated['text'],'sources':sources,'invalid_citations':invalid,
                'config':self.cfg,'retrieved_chunks':retrieved,'used_chunk_ids':[c['chunk_id'] for c in used],
                'context_dropped_chunks':len(retrieved)-len(used),'prompt_tokens':prompt_tokens,
                'usage':generated['usage'],'finish_reason':generated['finish_reason'],
                'timings':{'embedding_seconds':embedding_seconds,'search_seconds':search_seconds,
                           'generation_seconds':generated['seconds'],'total_seconds':time.perf_counter()-started}}
