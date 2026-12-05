"""Run the v3 regression set against a locally running kit and a vector-only baseline."""

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from statistics import median


ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / 'lab5/v3_cases.json'
BASE_PROMPT = ('Ты ассистент МГТУ имени Г. И. Носова. Отвечай кратко по найденным фрагментам. '
               'Если в них нет ответа, скажи об этом. Укажи источник.')


def bridge(config, prompt, question):
    body = {'model': config['chat_model'], 'stream': False, 'messages': [
        {'role': 'system', 'content': prompt}, {'role': 'user', 'content': question},
    ]}
    request = urllib.request.Request(f"http://127.0.0.1:{config['mcp_port']}/api/chat",
                                     data=json.dumps(body, ensure_ascii=False).encode(),
                                     headers={'Content-Type': 'application/json'})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=160) as response:
        return json.load(response)


def baseline(kb, config, question):
    retrieved = kb.search_documents(question, limit=5, only_relevant=False)['results']
    contexts = '\n\n'.join(f'[{i}] {row.get("source", "")}\n{row["text"]}'
                           for i, row in enumerate(retrieved, 1))
    response = kb.ollama('/api/chat', {
        'model': config['chat_model'], 'stream': False, 'think': False,
        'options': {'num_ctx': config['context'], 'num_predict': config['max_output_tokens'], 'temperature': 0.1},
        'messages': [{'role': 'system', 'content': BASE_PROMPT},
                     {'role': 'user', 'content': f'{question}\n\n{contexts}'}],
    }, timeout=160)
    indices = set(re.findall(r'\[(\d+)\]', response['message']['content']))
    response['baseline_source_urls'] = [row['source'] for i, row in enumerate(retrieved, 1)
                                        if str(i) in indices and row.get('source')]
    return response


def evaluate(cases, kb, config, prompt):
    rows = []
    for case in cases:
        variants = ('A', 'B') if case['category'] in ('local', 'staff') else ('B',)
        for variant in variants:
            start = time.perf_counter()
            if variant == 'A':
                result = baseline(kb, config, case['question'])
            else:
                result = bridge(config, prompt, case['question'])
            seconds = time.perf_counter() - start
            answer = result['message']['content']
            urls = result.get('baseline_source_urls', [])
            facts = all(re.search(pattern, answer, re.I) for pattern in case['facts'])
            prohibited = bool(case.get('forbidden') and re.search(case['forbidden'], answer, re.I))
            source = case.get('source_contains', '')
            cited = not source or source.casefold() in (answer + '\n' + '\n'.join(urls)).casefold()
            row = {'id': case['id'], 'category': case['category'], 'variant': variant, 'answer': answer,
                   'selected_source_urls': urls, 'seconds': round(seconds, 3), 'facts': facts,
                   'source': cited, 'pass': facts and cited and not prohibited,
                   'generated_tokens': result.get('eval_count', 0)}
            rows.append(row)
            print(case['id'], variant, row['pass'], row['seconds'], flush=True)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kit', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    kit = args.kit.resolve()
    os.environ['MGTU_ROOT'] = str(kit)
    os.environ['MGTU_PROJECT'] = 'mgtu'
    sys.path.insert(0, str(kit))
    from mgtu_mcp import knowledge as kb

    cases = json.loads(CASES.read_text(encoding='utf-8'))
    config = kb.config()
    prompt = (kit / 'config/system_prompt.ru.md').read_text(encoding='utf-8')
    ids = {m['name']: m['digest'] for m in kb.ollama('/api/tags')['models']}
    applicable = {config['chat_model']: ids[config['chat_model']], config['embedding_model']: ids[config['embedding_model']]}
    started = datetime.now().astimezone().isoformat(timespec='seconds')
    kb.search_documents(cases[0]['question'], limit=1)
    rows = evaluate(cases, kb, config, prompt)
    result = {'started_at': started, 'context_tokens': config['context'], 'models': applicable,
              'benchmark_sha256': hashlib.sha256(CASES.read_bytes()).hexdigest(), 'rows': rows}
    for variant in ('A', 'B'):
        subset = [row for row in rows if row['variant'] == variant and row['category'] in ('local','staff')]
        if subset:
            result[variant] = {'passed': sum(row['pass'] for row in subset), 'count': len(subset),
                               'median_seconds': round(median(row['seconds'] for row in subset), 3)}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
