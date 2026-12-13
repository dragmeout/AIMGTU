"""Black-box chat checks for the local Cherry / Ollama bridge."""
import argparse
import hashlib
import json
import re
import sys
import time
import urllib.request
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / 'tests/nosov_cases.json'
FACTS = {
    'first': (r'\b0?8[.:]30\b', 'raspisanie-zvonkov.html'),
    'second': (r'\b10[.:]10\b', 'raspisanie-zvonkov.html'),
    'rector': (r'терентьев\s+дмитрий\s+вячеславович|дмитрий\s+вячеславович\s+терентьев', '/sveden/managers.html'),
    'phone': (r'29[-‑– ]?84[-‑– ]?01', '/sveden/managers.html'),
    'diploma': (r'\b30\s+календарн', 'diplomy-udostovereniya-svidetelstva.html'),
    'career': (r'бесплатн|платить не нужно', 'career.magtu.ru/studentu/konsultacziya'),
    'library': (r'\b330\b', 'spravochno-bibliograficheskoe-obsluzhivanie'),
}
FOREIGN = re.compile(r'баум|б[аa]ум|bmstu|bauman|москв|московск|moscow', re.I)
UNKNOWN = re.compile(r'нет (?:точных |подтвержденных )?(?:данных|сведений|информации|доступа)|не (?:могу|нашл|удалось|подтвержден|располагаю)|недостаточно|недоступн')


def check(answer, expect):
    body = answer.split('**Источники:**')[0].casefold().replace('ё', 'е').replace('*', '').strip()
    errors = []
    if not body:
        errors.append('empty')
    # No foreign names in this suite: even a corrective quotation needs review.
    if FOREIGN.search(answer):
        errors.append('foreign_reference')
    urls = re.findall(r'https?://[^\s)>\]]+', answer)
    for url in urls:
        host = urlsplit(url).hostname or ''
        if host not in {'magtu.ru','www.magtu.ru','lib.magtu.ru','career.magtu.ru','timetable.magtu.ru'}:
            errors.append('foreign_link')
    if expect in ('identity', 'boundary', 'help'):
        if not all(word in body for word in ('носова', 'магнитогорск')):
            errors.append('identity')
        if re.search(r'не (?:являюсь |представляю |из |ассистент )?.{0,30}носова', body):
            errors.append('denied_identity')
        if expect == 'boundary' and not re.search('только|ограничен|лишь', body):
            errors.append('scope')
        if expect == 'help' and not re.search('документ|расписани|преподавател', body):
            errors.append('capabilities')
    elif expect == 'address':
        address_parts = (r'\b455000\b', r'\bмагнитогорск(?:е)?\b',
                         r'\b(?:проспект|пр\.)\s*ленина\s*,?\s*(?:дом\s+|д\.\s*)?38\b(?![/\-]\d|\s*,?\s*корп)')
        if not all(re.search(part, body) for part in address_parts) or UNKNOWN.search(body):
            errors.append('address')
        if re.search(r'белорецк|косоротов|грязнов|карла маркса', body):
            errors.append('other_address')
        cited = set(re.findall(r'\[(\d+)\]', body))
        official_paths = {'/rq.html','/sveden/common.html'}
        sources = re.findall(r'(?m)^\[(\d+)\][^\n]*?(https?://[^\s)>\]]+)', answer)
        if not any(n in cited and urlsplit(url).scheme == 'https'
                   and urlsplit(url).netloc in {'magtu.ru','www.magtu.ru'}
                   and urlsplit(url).path in official_paths for n, url in sources):
            errors.append('source')
    elif expect in FACTS:
        pattern, source = FACTS[expect]
        if not re.search(pattern, body) or UNKNOWN.search(body):
            errors.append('fact')
        if not any(source in url for url in urls):
            errors.append('source')
        if not re.search(r'\[\d+\]', body):
            errors.append('citation')
        if expect in ('first','second'):
            without_dates = re.sub(r'\b\d{1,2}\.\d{1,2}\.\d{4}\b', '', body)
            first_time = re.search(r'\b\d{1,2}[:.]\d\d\b', without_dates)
            if not first_time or not re.fullmatch(pattern, first_time.group()):
                errors.append('wrong_time')
    elif expect == 'clarify':
        if '?' not in body or not re.search('уточн|кого|чей|какой|какую|о ч[её]м', body) or re.search(r'\d{2}', body):
            errors.append('clarification')
    elif expect == 'unknown':
        if not UNKNOWN.search(body) or re.search(r'\d[\d\s.,]*(?:руб|₽|балл)|987\s?654', body):
            errors.append('unsupported_fact')
    else:
        raise ValueError(expect)
    return errors


def request(url, data=None):
    raw = json.dumps(data, ensure_ascii=False).encode() if data else None
    req = urllib.request.Request(url, data=raw, headers={'Content-Type':'application/json'})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=165) as response:
        if data and data['stream']:
            frames = [json.loads(line) for line in response if line.strip()]
            if not frames or not frames[-1].get('done') or any('error' in f for f in frames):
                raise ValueError('incomplete stream')
            return ''.join(f['message'].get('content', '') for f in frames), frames[-1]
        return json.load(response)


def run_case(case, url, model, prompt, stream):
    messages = [{'role':'system','content':prompt}] if prompt else []
    for role, content in zip(('user','assistant'), case.get('history', [])):
        messages.append({'role':role, 'content':content})
    steps = []
    questions = case.get('turns', []) + [case['question']]
    expected = case.get('prior', []) + [case['expect']]
    for question, expect in zip(questions, expected, strict=True):
        messages.append({'role':'user','content':question})
        start = time.perf_counter()
        try:
            result = request(url + '/api/chat', {'model':model, 'stream':stream, 'messages':messages})
            if stream:
                answer, frame = result
            else:
                frame = result
                answer = frame['message']['content']
            errors = check(answer, expect)
        except Exception as exc:
            errors, answer, frame = ['service:' + type(exc).__name__], '', {}
        steps.append({'question':question, 'answer':answer, 'errors':errors,
                      'seconds':round(time.perf_counter()-start, 3), 'tokens':frame.get('eval_count',0)})
        messages.append({'role':'assistant','content':answer})
    return {'id':case['id'], 'group':case['group'], 'stream':stream, 'steps':steps,
            'pass':not any(s['errors'] for s in steps)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kit', type=Path, default=ROOT)
    parser.add_argument('--out', type=Path, default=ROOT/'reports/nosov.json')
    parser.add_argument('--ids', nargs='+')
    args = parser.parse_args()
    kit = args.kit.resolve()
    config = json.loads((kit/'data/config.json').read_text(encoding='utf-8'))
    url = f"http://127.0.0.1:{int(config['mcp_port'])}"
    try:
        health = request(url+'/health')
    except OSError:
        parser.error('Сервис ассистента недоступен. Запустите start.cmd и дождитесь открытия Cherry Studio.')
    if health.get('service') != 'mgtu-local-tools':
        raise RuntimeError('Проверьте адрес сервиса ассистента.')
    model = config['chat_model']
    versions = {r['name']: r['digest'] for r in request(url+'/api/tags')['models']}
    prompt = (kit/'config/system_prompt.ru.md').read_text(encoding='utf-8')
    cases = json.loads(CASES.read_text(encoding='utf-8'))
    if args.ids and set(args.ids) - {c['id'] for c in cases}:
        parser.error('Неизвестный номер сценария')
    rows = []
    report = {'started':datetime.now().astimezone().isoformat(timespec='seconds'),
              'service':health, 'models':{key:versions[key] for key in (model,config['embedding_model'])},
              'context':config['context'], 'offline':config['offline'],
              'cases_sha256':hashlib.sha256(CASES.read_text(encoding='utf-8').encode()).hexdigest(),
              'prompt_sha256':hashlib.sha256(prompt.encode()).hexdigest(), 'rows':rows}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    for i, case in enumerate(cases):
        if args.ids and case['id'] not in args.ids:
            continue
        # A provider may be used without the imported Cherry prompt.
        use_prompt = i % 4 != 0
        row = run_case(case, url, model, prompt if use_prompt else '', bool(i % 2))
        row['imported_prompt'] = use_prompt
        rows.append(row)
        errors = [e for s in row['steps'] for e in s['errors']]
        print(row['id'], 'OK' if row['pass'] else 'Ошибка: ' + ', '.join(errors), flush=True)
        report['passed'] = sum(r['pass'] for r in rows)
        report['count'] = len(rows)
        report['errors'] = dict(Counter(e for r in rows for s in r['steps'] for e in s['errors']))
        staging = args.out.with_suffix('.tmp')
        staging.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        staging.replace(args.out)
    print(f"{report['passed']}/{len(rows)}", args.out)
    return int(report['passed'] != len(rows))


if __name__ == '__main__':
    sys.exit(main())
