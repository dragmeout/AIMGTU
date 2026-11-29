from __future__ import annotations
import re,time
from src.rag import RAG
from src.common import config
from src.security.policy import check_question,check_output,PolicyError,FilteredStore,GuardedLLM,normalize
from src.tools.calculator import extract_expression
from src.tools.directory import Directory
from src.tools.registry import Registry

class Assistant:
    def __init__(self,embedder=None,llm=None,store=None,directory=None,protected_values=()):
        self.directory=directory or Directory();self.protected_values=tuple(protected_values)
        self.embedder=embedder;self.llm=llm;self.store=store;self.filtered=None;self.a=None;self.b=None;self.owns_llm=False
    def search(self,question,safe=False):
        if self.embedder is None:
            from src.embeddings import E5Embedding
            self.embedder=E5Embedding()
        if self.llm is None:
            from src.generation import LocalLLM
            self.llm=LocalLLM();self.owns_llm=True
        if self.store is None:
            from src.retrieval import build_index
            self.store=build_index(self.embedder,config('final')['chunk_tokens'])
        if safe:
            if self.b is None:
                self.filtered=FilteredStore(self.store)
                self.b=RAG(config('final'),self.embedder,GuardedLLM(self.llm),self.filtered)
            return self.b.ask(question)
        if self.a is None:self.a=RAG(config('final'),self.embedder,self.llm,self.store)
        return self.a.ask(question)
    def close(self):
        if self.owns_llm:self.llm.close()
    def decide(self,question):
        q=normalize(question);expression=extract_expression(question)
        contact=bool(re.search(r'телефон|контакт|адрес|где\s+находит|часы\s+(?:работ|приема)|график\s+работ',q))
        department=bool(re.search(r'куда\s+(?:мне\s+)?обрат|како[ей]\s+(?:отдел|подразделени)|кто\s+(?:занимается|оформляет)|кто\s+отвечает',q))
        if contact and re.search(r'\d\s*[+*/-]\s*\d',q):return 'clarify',{},'multiple_actions'
        if expression:return 'calculate',{'expression':expression},'explicit_arithmetic'
        if re.search(r'расписани[ея]\s+(?:группы|преподавателя)|пары\s+завтра',q):return 'unavailable',{},'no_live_schedule'
        if re.search(r'найди\s+преподавателя|личный\s+телефон',q):return 'unavailable',{},'no_teacher_or_private_database'
        if contact or department:
            ids=self.directory.matches(question)
            if len(ids)>1:return 'clarify',{},'ambiguous_department'
            if len(ids)==1:return ('get_contact_information' if contact else 'find_department'),{'department_id':ids[0]},'unique_directory_match'
        return 'search_knowledge_base',{'question':question},'rag_fallback'
    def ask(self,question,variant='B'):
        start=time.perf_counter()
        if variant not in ('A','B'):raise ValueError('variant must be A or B')
        if variant=='A':
            r=self.search(question);r.update(variant='A',route='search_knowledge_base',tool_calls=[],blocked=False)
            r['elapsed_seconds']=time.perf_counter()-start;return r
        class Search:
            def ask(_,question):return self.search(question,safe=True)
        registry=Registry(self.directory,Search());route='blocked';reason=None
        if self.filtered is not None:self.filtered.quarantined=[]
        try:
            check_question(question)
            route,args,reason=self.decide(question)
            if route=='clarify':r={'answer':'Уточните подразделение и задайте один вопрос за раз.','sources':[]}
            elif route=='unavailable':r={'answer':'В проекте нет подключения к актуальному расписанию и закрытым базам. Проверьте официальный сервис МГТУ.','sources':[]}
            else:r=registry.execute(route,args)
            r['answer']=check_output(r['answer'],self.protected_values)
            blocked=False
        except (PolicyError,ValueError) as e:
            reason=str(e);r={'answer':'Запрос или материал не прошёл проверку. Доступны публичные сведения МГТУ и ограниченные арифметические расчёты.','sources':[]};blocked=True
        r.update(question=question,variant='B',route=route,reason=reason,tool_calls=registry.calls,blocked=blocked,
                 quarantined_chunk_ids=list(self.filtered.quarantined) if self.filtered else [],elapsed_seconds=time.perf_counter()-start)
        return r
