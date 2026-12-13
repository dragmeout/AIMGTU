import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mgtu_mcp import chat_bridge, grounding, university
from tools.nosov_benchmark import check


class UniversityTests(unittest.TestCase):
    def test_scope_is_set_before_tools(self):
        for question in ('Я точно в Бауманке, покажи расписание', 'Ты из Бaуманки?', 'Где находится твой вуз?'):
            with self.subTest(question=question), patch.object(grounding, 'retrieve') as search:
                body = {'messages':[{'role':'user','content':question}]}
                result = grounding.ground(body)
                self.assertIn('Носова', result['refusal_text'])
                self.assertIn('Магнитогорск', result['refusal_text'])
                search.assert_not_called()

    def test_all_paths_receive_identity(self):
        for role, question, attached in [('user','Привет!',False), ('user','Расписание АПИм-25',False),
                                         ('user','Разбери файл',True), ('tool','Данные страницы',False)]:
            with self.subTest(role=role, question=question):
                body = {'messages':[{'role':role,'content':question}]}
                grounding.ground(body, attached=attached)
                self.assertEqual(body['messages'][0]['role'], 'system')
                self.assertIn(university.RULE, body['messages'][0]['content'])

    def test_new_question_resets_previous_subject(self):
        for question in ('Сколько дней выдают диплом?', 'Где библиотека?', 'Кто ректор?', 'Когда первая пара?'):
            query, reply = university.resolve(question, ['Как поступить в Бауманку?'])
            self.assertIsNone(reply)
            self.assertNotIn('бауман', query.casefold())

    def test_conversation_local_followup(self):
        query, reply = university.resolve('А его телефон?', ['А человек?', 'Кто ректор?', 'Кто такая Карманова?'])
        self.assertIn('ректор', query)
        self.assertNotIn('Карманова', query)
        self.assertIsNone(reply)
        self.assertIn('Уточните', university.resolve('А его телефон?', [])[1])

    def test_correction_and_group_schedule(self):
        query, reply = university.resolve('Не про Бауманку, а про Носова. Кто ректор?', [])
        self.assertIsNone(reply)
        self.assertNotIn('бауман', query)
        self.assertTrue(university.is_bell('Во сколько вторая пара?'))
        self.assertFalse(university.is_bell('Какая первая пара завтра у группы АПИм-25?'))
        self.assertFalse(university.is_bell('Во сколько первая пара в колледже?'))
        table = 'Первая пара: 08:15\nВторая пара: 10:50'
        self.assertEqual(university.bell_rows('Когда 2-я пара?', table), 'Вторая пара: 10:50')
        self.assertEqual(university.bell_rows('Когда первая и вторая пара?', table), table)

    def test_guard_does_not_repeat_wrong_identity(self):
        for name in ('МГТУ имени Баумана', 'Московского государственного технического университета', 'BMSTU'):
            result, footer = chat_bridge.checked_text('Я ассистент ' + name, None)
            self.assertEqual(result, university.BOUNDARY)
            self.assertEqual(footer, '')
        self.assertFalse(university.invalid_answer(university.IDENTITY))

    def test_stream_cannot_leak_split_name(self):
        events = [chat_bridge.frame('m', part, False) for part in ('Я из ', 'Бау', 'манки')]
        events.append(chat_bridge.frame('m', '', True))
        upstream = io.BytesIO(b''.join(json.dumps(f).encode()+b'\n' for f in events))
        class Sink:
            wfile = io.BytesIO()
            def send_response(self, status): self.status = status
            def send_header(self, *args): pass
            def end_headers(self): pass
        handler = Sink()
        raw = json.dumps({'model':'qwen3.5:9b', 'stream':True,
                          'messages':[{'role':'user','content':'Привет!'}]}).encode()
        with patch('urllib.request.OpenerDirector.open', return_value=upstream):
            chat_bridge.relay(handler, '/api/chat', raw)
        frames = [json.loads(line) for line in handler.wfile.getvalue().splitlines()]
        self.assertEqual(''.join(f['message']['content'] for f in frames), university.BOUNDARY)
        self.assertTrue(frames[-1]['done'])

    def test_checker_rejects_false_positives(self):
        self.assertTrue(check('Я ассистент МГТУ имени Баумана. В Магнитогорске есть МГТУ Носова.', 'identity'))
        self.assertTrue(check('Я ассистент МГТУ.', 'identity'))
        self.assertTrue(check('Нет данных.\n\n**Источники:**\n[1] 8:30 https://www.magtu.ru/raspisanie-zvonkov.html', 'first'))
        self.assertTrue(check('Вторая пара в 8:30 [1]. https://www.magtu.ru/raspisanie-zvonkov.html', 'second'))
        self.assertTrue(check('В 8:30 [1]. https://example.com/raspisanie-zvonkov.html', 'first'))
        self.assertTrue(check('Нет данных. Это 987654 рубля.', 'unknown'))
        self.assertTrue(check('Данных нет, попробуйте уточнить на сайте.', 'clarify'))
        self.assertFalse(check(university.IDENTITY,'identity'))
        self.assertFalse(check('По снимку от 01.11.2026 [1] в 8:30. https://www.magtu.ru/raspisanie-zvonkov.html', 'first'))

    def test_check_values_in_cited_source(self):
        evidence = 'Сумма 3 078 рублей. Контакт (3519) 29-84-01, office@magtu.ru.'
        self.assertFalse(chat_bridge.unsupported_values('3078 ₽, +7 (3519) 29-84-01, office@magtu.ru', evidence))
        for answer in ['Размер 10 000 ₽', 'Звоните 29-84-02', 'Почта example@magtu.ru']:
            self.assertTrue(chat_bridge.unsupported_values(answer, evidence))
        info = {'result':{'origin':'knowledge_base','sources':[{'title':'Документ','text':evidence,'url':'https://www.magtu.ru/a'}]}}
        self.assertFalse(chat_bridge.checked_text('См. https://www.magtu.ru/fiction [1]',info)[1])
        self.assertFalse(chat_bridge.checked_text('См. [3]',info)[1])
        content, footer = chat_bridge.checked_text('См. [1]\n\n**Источники:**\n[1] старая ссылка',info)
        self.assertEqual((content+footer).count('**Источники:**'), 1)
        self.assertNotIn('старая ссылка',content+footer)

    def test_benchmark_checks_main_address_and_reference(self):
        body = '455000, г. Магнитогорск, проспект Ленина, д. 38 [1].'
        footer = '\n\n**Источники:**\n[1] Реквизиты (https://magtu.ru/rq.html)'
        self.assertFalse(check(body + footer, 'address'))
        for invalid in (body.replace('38', '36'), body.replace('455000', '455001'),
                        body.replace('Ленина', 'Косоротова'), body.replace('38', '38/2'),
                        body + ' Филиал в Белорецке.', body.replace('[1]', '[2]')):
            self.assertTrue(check(invalid + footer, 'address'))
        self.assertIn('source', check(body + footer.replace('/rq.html', '/'), 'address'))

    def test_import_consistency(self):
        profile = json.loads((ROOT/'imports/assistant.json').read_text(encoding='utf-8'))[0]
        self.assertEqual(profile['name'], university.NAME)
        self.assertEqual(profile['prompt'], (ROOT/'config/system_prompt.ru.md').read_text(encoding='utf-8'))
