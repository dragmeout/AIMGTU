"""Strict grounding: answers only from the knowledge base or official MGTU sites."""
import io,json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from mgtu_mcp import knowledge as kb
from mgtu_mcp import web,grounding,chat_bridge
from mgtu_mcp.__main__ import call_tool

# Two-dimensional fake embeddings: «стипендия» texts point to (1,0), the rest to (0,1).
def fake_embed(texts,query=False):
    out=[]
    for t in texts:
        out.append([1.0,0.0] if 'стипенд' in t.casefold() else [0.0,1.0] if 'общежит' in t.casefold() else [0.6,0.8])
    return out

def fake_api(path,*a,**k):return {'models':[{'name':'qwen3-embedding:0.6b','digest':'test'}]}

class Project:
    def __enter__(self):
        self.tmp=tempfile.TemporaryDirectory();root=Path(self.tmp.name);docs=root/'documents';docs.mkdir()
        (docs/'стипендии.txt').write_text('Государственная академическая стипендия назначается по итогам сессии.',encoding='utf-8')
        (docs/'общежитие.txt').write_text('Заселение в общежитие проводится по приказу.',encoding='utf-8')
        self.patches=[patch.multiple(kb,PROJECT_ROOT=root,DOCUMENTS=docs,INDEX=root/'index.sqlite'),patch.object(kb,'embed',side_effect=fake_embed),patch.object(kb,'ollama',side_effect=fake_api)]
        for p in self.patches:p.start()
        kb._SYNC.update(signature=None,state=None);kb._VECTORS.update(key=None,rows=[])
        kb.synchronize_if_changed()  # index built with the reference embeddings
        return self
    def __exit__(self,*a):
        for p in reversed(self.patches):p.stop()
        self.tmp.cleanup()

class Handler:
    def __init__(self):self.wfile=io.BytesIO();self.status=None;self.replied=None
    def send_response(self,code):self.status=code
    def send_header(self,*a):pass
    def end_headers(self):pass
    def reply(self,status,data=None):self.status=status;self.replied=data

class GroundingTest(unittest.TestCase):
    def test_threshold_marks_irrelevant_neighbours(self):
        with Project():
            r=kb.search_documents('Когда назначают стипендию?')
            self.assertTrue(r['found']);self.assertIn('стипендия',r['results'][0]['text'])
            self.assertTrue(r['results'][0]['relevant']);self.assertFalse(r['results'][-1]['relevant'])
            only=kb.search_documents('Когда назначают стипендию?',only_relevant=True)
            self.assertEqual(len(only['results']),1)
            # Unrelated question: nearest neighbours exist but none passes the threshold.
            with patch.object(kb,'embed',side_effect=lambda t,query=False:[[-0.6,-0.8] for _ in t]):
                miss=kb.search_documents('Какая погода на Марсе?')
            self.assertFalse(miss['found']);self.assertIn('нет фрагментов',miss['note'])

    def test_sync_is_cached_until_files_change(self):
        with Project() as p:
            with patch.object(kb,'synchronize',wraps=kb.synchronize) as sync:
                kb.search_documents('стипендия');kb.search_documents('стипендия')
                self.assertEqual(sync.call_count,0)
                (kb.DOCUMENTS/'новый.txt').write_text('Повышенная стипендия.',encoding='utf-8')
                kb.search_documents('стипендия');self.assertEqual(sync.call_count,1)

    def test_web_only_official_hosts(self):
        for url in ['https://example.com/','https://www.bing.com/search?q=x','https://magtu.ru.evil.com/','https://evilmagtu.ru/']:
            with self.subTest(url=url),self.assertRaises(web.WebError):web.safe_target(url)
        self.assertTrue(web.official('https://career.magtu.ru/x'));self.assertTrue(web.official('https://timetable.magtu.ru/'))
        with self.assertRaises(ValueError):call_tool('web_search',{'query':'ректор','provider':'bing'})
        with self.assertRaises(web.WebError):web.web_search('ректор',provider='brave')

    def test_web_search_has_no_external_engine_and_knows_teachers(self):
        with patch.object(web,'fetch',side_effect=web.WebError('нет сети')) as f:
            r=web.web_search('Где найти страницу преподавателя кафедры?')
        called=[c.args[0] for c in f.call_args_list]
        self.assertTrue(all(web.official(u) for u in called));self.assertEqual(len(called),1)
        self.assertEqual(r['results'][0]['url'],'https://magtu.ru/staff/personalnye-stranitsy-prepodavatelej.html')
        self.assertTrue(all(web.official(x['url']) for x in r['results']))
        hits=web.catalogue_search('правила внутреннего распорядка в общежитиях')
        self.assertTrue(hits and 'obshchezhit' in hits[0]['url'])

    def test_live_site_alias_and_explicit_search(self):
        self.assertEqual(web.main_site_url('https://www.magtu.ru/page?a=1'), 'https://magtu.ru/page?a=1')
        for other in ['https://www.magtu.ru.example.org/', 'https://career.magtu.ru/', 'https://www.magtu.ru:1234/']:
            self.assertEqual(web.main_site_url(other),other)
        page = {'url':'https://magtu.ru/grants', 'title':'Стипендии', 'text':'Условия', 'score':0.8, 'fetched_at':'2026-12-13'}
        with Project(), patch.object(grounding, 'official_passages',return_value=([page],[])) as search:
            self.assertEqual(grounding.retrieve('Когда назначают стипендию?')['origin'],'knowledge_base')
            search.assert_not_called()
            self.assertEqual(grounding.retrieve('Проверь на сайте МГТУ: стипендия')['origin'],'official_site')
            self.assertEqual(search.call_args.args[0],'стипендия')

    def test_certificate_exception_is_scoped(self):
        import ssl
        from unittest.mock import MagicMock
        for host,code,public in [('lib.magtu.ru',62,True), ('magtu.ru',10,True),
                                 ('career.magtu.ru',10,False), ('example.com',10,True)]:
            error=ssl.SSLCertVerificationError()
            error.verify_code=code
            with patch('socket.create_connection') as connect, patch('ssl.create_default_context') as context:
                context.return_value.wrap_socket.side_effect=error
                with self.assertRaises(ssl.SSLCertVerificationError):
                    web.connect_https('127.0.0.1',443,host,1,public)
                self.assertEqual(connect.call_count,1)
        error=ssl.SSLCertVerificationError()
        error.verify_code=10
        standard, retry = MagicMock(), MagicMock()
        standard.wrap_socket.side_effect=error
        retry.verify_flags=0
        retry.wrap_socket.return_value.getpeercert.return_value={
            'notBefore':'Jan  1 00:00:00 2020 GMT','notAfter':'Jan  1 00:00:00 2021 GMT'}
        with patch('socket.create_connection'), patch('ssl.create_default_context', side_effect=[standard,retry]):
            _, expired = web.connect_https('127.0.0.1',443,'lib.magtu.ru',1,True)
            self.assertTrue(expired)
            self.assertEqual(retry.verify_flags,web.NO_CHECK_TIME)
        source={'title':'Библиотека','url':'https://lib.magtu.ru/','tls_warning':'Срок сертификата истёк: lib.magtu.ru'}
        footer=grounding.sources_footer({'origin':'official_site','sources':[source]},'Ответ [1]')
        self.assertIn(source['tls_warning'],footer)

    def test_main_address_routes_to_requisites_and_uses_labelled_snapshot(self):
        for question in ('Адрес МГТУ НОСОВА?', 'Где находится МГТУ им. Г. И. Носова?',
                         'Проверь на сайте МГТУ: адрес главного корпуса'):
            query, _ = grounding.question_from([{'role':'user','content':question}])
            self.assertIsNotNone(query)
            self.assertTrue(grounding.university.is_main_address(query))
        for question in ('Адрес филиала МГТУ Носова?', 'Где находится колледж МГТУ?',
                         'Адрес электронной почты МГТУ Носова?'):
            self.assertFalse(grounding.university.is_main_address(question))

        address = '455000, г. Магнитогорск, пр. Ленина, 38'
        page = {'url':'https://magtu.ru/rq.html','fetched_at':'2026-12-13',
                'text':f'Адрес: {address}\nТелефон: 123'}
        with patch.object(web, 'fetch_page', return_value=page):
            result = grounding.retrieve('Адрес МГТУ Носова?')
            self.assertEqual(result['origin'], 'official_site')
            self.assertEqual(result['sources'][0]['text'], f'Адрес: {address}')

        with Project(), kb.connect() as db:
            base = {'source':'https://www.magtu.ru/sveden/common.html','title':'Основные сведения'}
            for locator, value in (('Образовательная организация → Филиал', '453500, г. Белорецк'),
                                   ('Образовательная организация', address)):
                meta = json.dumps({**base,'locator':locator}, ensure_ascii=False)
                db.execute('INSERT INTO chunks (content, metadata) VALUES (?, ?)',
                           (f'Адрес местонахождения: {value}', meta))
            db.commit()
            with patch.object(web, 'fetch_page', side_effect=web.WebError('Нет связи')):
                result = grounding.retrieve('Адрес МГТУ Носова?')
                self.assertEqual(result['origin'], 'knowledge_base')
                self.assertEqual(result['sources'][0]['text'], f'Адрес местонахождения: {address}')

    def test_question_routing(self):
        q,latest=grounding.question_from([{'role':'user','content':'Кто ректор МГТУ?'},{'role':'assistant','content':'...'},{'role':'user','content':'А его телефон?'}])
        self.assertIn('ректор',q);self.assertEqual(latest,'А его телефон?')
        self.assertEqual(grounding.question_from([{'role':'user','content':'x'},{'role':'tool','content':'{}'}]),(None,None))
        self.assertFalse(grounding.needs_grounding('Привет!'))
        self.assertFalse(grounding.needs_grounding('Расписание АПИм-25 на завтра'))

    def test_staff_profile_takes_precedence_over_generic_retrieval(self):
        url = 'https://www.magtu.ru/staff/personalnye-stranitsy-prepodavatelej/item/testov.html'
        profile = {'status': 'found', 'name': 'Карманова Екатерина Владимировна', 'url': url,
                   'department': 'Кафедра бизнес-информатики', 'position': 'Доцент',
                   'contacts': ['Рабочий кабинет 249а'], 'fetched_at': '2026-12-05'}
        for messages, expected in (
            ([{'role': 'user', 'content': 'Что за преподаватель Карманова Е.В.?'}], 'Карманова Е. В.'),
            ([{'role': 'user', 'content': 'Кто таая Чусавитина?'}], 'Чусавитина'),
            ([{'role': 'user', 'content': 'Телефон Кармановой?'}], 'Карманова'),
            ([{'role': 'user', 'content': 'Кто такая Карманова?'}, {'role': 'assistant', 'content': 'Доцент.'},
              {'role': 'user', 'content': 'А какой у неё номер?'}], 'Карманова'),
        ):
            with self.subTest(question=messages[-1]['content']), patch.object(grounding, 'find_teacher', return_value=profile) as find, \
                    patch.object(grounding, 'retrieve', side_effect=AssertionError('profile should take precedence')):
                result = grounding.ground({'messages': messages})['result']
                find.assert_called_once_with(expected)
                self.assertEqual(result['origin'], 'staff_directory')
                self.assertIn('Рабочий кабинет 249а', messages[-1]['content'])
                self.assertIn(f']({url})', grounding.sources_footer(result, 'Рабочий кабинет 249а.'))
        self.assertIsNone(grounding.staff_name('Где узнать телефон центра карьеры?'))
        self.assertTrue(grounding.needs_grounding('Как оформить академический отпуск?'))

    def test_ground_injects_numbered_context(self):
        with Project():
            body={'model':'qwen3.5:9b','messages':[{'role':'system','content':'base'},{'role':'user','content':'Когда назначают стипендию?'}]}
            info=grounding.ground(body)
        self.assertFalse(info['refuse']);self.assertEqual(info['result']['origin'],'knowledge_base')
        self.assertIn('<grounding_context',body['messages'][-1]['content']);self.assertIn('[1]',body['messages'][-1]['content'])
        self.assertTrue(body['messages'][0]['content'].startswith('СТРОГИЙ РЕЖИМ'));self.assertLessEqual(body['options']['temperature'],0.1)
        footer=grounding.sources_footer(info['result'],'Назначается по итогам сессии [1].')
        self.assertIn('Источники',footer);self.assertIn('стипендии',footer)

    def test_falls_back_to_official_site_then_refuses(self):
        page={'url':'https://www.magtu.ru/x.html','title':'Стипендии','text':'Размер стипендии утверждается приказом ректора.','fetched_at':'2026-12-01T00:00:00'}
        with Project():
            body={'model':'qwen3.5:9b','messages':[{'role':'user','content':'Сколько стоит обучение в Гарварде?'}]}
            with patch.object(kb,'embed',side_effect=lambda t,query=False:[[-0.6,-0.8] if query else [0.0,1.0] for _ in t]),\
                 patch.object(web,'web_search',return_value={'results':[{'url':'https://www.magtu.ru/x.html'}],'errors':[]}),patch.object(web,'fetch_page',return_value=page):
                info=grounding.ground(body)
            self.assertTrue(info['refuse']);self.assertIn('не нашлось',info['refusal_text'])
            body={'model':'qwen3.5:9b','messages':[{'role':'user','content':'Как утверждают размер выплаты?'}]}
            with patch.object(kb,'embed',side_effect=lambda t,query=False:[[0.0,-1.0] if query else ([0.0,-1.0] if 'приказом' in t[0] else [1.0,0.0]) for _ in t]),\
                 patch.object(web,'web_search',return_value={'results':[{'url':'https://www.magtu.ru/x.html'},{'url':'https://example.com/a'}],'errors':[]}),patch.object(web,'fetch_page',return_value=page) as fp:
                info=grounding.ground(body)
            self.assertFalse(info['refuse']);self.assertEqual(info['result']['origin'],'official_site')
            self.assertEqual([c.args[0] for c in fp.call_args_list],['https://www.magtu.ru/x.html'])
            self.assertIn('magtu.ru/x.html',body['messages'][-1]['content'])

    def test_relay_refuses_without_calling_model(self):
        with Project():
            raw=json.dumps({'model':'qwen3.5:9b','stream':True,'messages':[{'role':'user','content':'Какая погода на Марсе сегодня?'}]}).encode()
            h=Handler()
            with patch.object(kb,'config',return_value={'chat_model':'qwen3.5:9b','embedding_model':'qwen3-embedding:0.6b','ollama_url':'http://127.0.0.1:11439','offline':True}),\
                 patch.object(kb,'embed',side_effect=lambda t,query=False:[[-0.6,-0.8] for _ in t]),\
                 patch('urllib.request.OpenerDirector.open',side_effect=AssertionError('модель не должна вызываться')):
                chat_bridge.relay(h,'/api/chat',raw)
        frames=[json.loads(l) for l in h.wfile.getvalue().splitlines()]
        self.assertEqual(h.status,200);self.assertIn('не нашлось',frames[0]['message']['content']);self.assertTrue(frames[-1]['done'])

    def test_relay_streams_answer_with_sources_footer(self):
        class Upstream(io.BytesIO):
            def __enter__(self):return self
            def __exit__(self,*a):return False
        sent={}
        def fake_open(opener,request,timeout=None):
            sent['body']=json.loads(request.data)
            lines=[{'model':'qwen3.5:9b','message':{'role':'assistant','content':'По итогам сессии [1].'},'done':False},{'model':'qwen3.5:9b','message':{'role':'assistant','content':''},'done':True}]
            return Upstream(b''.join(json.dumps(l,ensure_ascii=False).encode()+b'\n' for l in lines))
        with Project():
            raw=json.dumps({'model':'qwen3.5:9b','stream':True,'messages':[{'role':'system','content':'base'},{'role':'user','content':'Когда назначают стипендию?'}]}).encode()
            h=Handler()
            with patch.object(kb,'config',return_value={'chat_model':'qwen3.5:9b','embedding_model':'qwen3-embedding:0.6b','ollama_url':'http://127.0.0.1:11439'}),\
                 patch('urllib.request.OpenerDirector.open',new=fake_open):
                chat_bridge.relay(h,'/api/chat',raw)
        self.assertIn('<grounding_context',sent['body']['messages'][-1]['content'])
        frames=[json.loads(l) for l in h.wfile.getvalue().splitlines()]
        self.assertIn('Источники',frames[1]['message']['content']);self.assertFalse(frames[1]['done']);self.assertTrue(frames[-1]['done'])

if __name__=='__main__':unittest.main()
