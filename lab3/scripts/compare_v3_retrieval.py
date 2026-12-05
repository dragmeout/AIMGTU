"""Compare three retrieval parameters on the packaged v3 SQLite index."""

import argparse
import json
import os
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from time import perf_counter
from urllib.parse import unquote


ROOT = Path(__file__).resolve().parents[2]
HOLDOUT = {'ORD-02','ORD-03','ORD-04','ORD-05','ORD-06','ORD-07','ORD-08','ORD-09',
           'ORD-11','ORD-12','ORD-13','ORD-14','ORD-16'}
NEGATIVES = ['Какой сейчас курс доллара к евро?', 'Назови столицу Австралии.',
             'Как сварить варенье из смородины?', 'В каком году открылась первая станция метро Парижа?']


@dataclass(frozen=True)
class Parameters:
    top_k: int = 5
    similarity: float = 0.55
    keyword_weight: float = 0.10


def candidates(kb, vectors, question):
    vector = kb.embed([question], query=True)[0]
    stems = kb.keyword_stems(question)
    results = []
    for _, text, meta, embedding in vectors:
        score = sum(a * b for a, b in zip(vector, embedding, strict=True))
        overlap = kb.keyword_overlap(stems, meta.get('title', '') + ' ' + text)
        file_meta = meta.get('file_metadata')
        status = file_meta.get('allowed_use', '') if isinstance(file_meta, dict) else ''
        penalty = 0.12 if 'dated_reference' in status or 'unsigned_template' in str(meta.get('status', '')) else 0
        results.append((score, overlap, penalty, meta['path'], unquote(meta.get('source') or '').rstrip('/')))
    return results


def select(kb, policy, candidates, params):
    ranked = sorted(candidates, key=lambda row: row[0] + params.keyword_weight * row[1] - row[2], reverse=True)
    settings = {**policy, 'kb_min_score': params.similarity}
    selected, counts = [], {}
    for score, overlap, _, path, url in ranked:
        if counts.get(path, 0) >= 2 or not kb.is_relevant(score, overlap, settings):
            continue
        selected.append(url)
        counts[path] = counts.get(path, 0) + 1
        if len(selected) == params.top_k:
            break
    return selected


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

    items = json.loads((ROOT / 'lab5/benchmark.json').read_text(encoding='utf-8'))
    cases = [(c['id'], c['question'], {unquote(s['url']).rstrip('/') for s in c['source']})
             for c in items if c['id'] in HOLDOUT]
    assert len(cases) == len(HOLDOUT)
    cases.extend((f'OUT-{i}', q, set()) for i, q in enumerate(NEGATIVES, 1))
    with kb.connect() as db:
        vectors = kb.load_vectors(db)
    policy = kb.grounding_policy()
    default = Parameters(policy['kb_top_k'], policy['kb_min_score'])
    started = perf_counter()
    measurements = [(ident, expected, candidates(kb, vectors, question)) for ident, question, expected in cases]
    values = {'top_k': (2, 5, 8), 'similarity': (0.45, 0.55, 0.65), 'keyword_weight': (0, 0.10, 0.20)}
    models = kb.ollama('/api/tags')['models']
    model = next(m for m in models if m['name'] == kb.config()['embedding_model'])
    report = {'embedding_model': model['name'], 'embedding_digest': model['digest'], 'chunks': len(vectors),
              'positive_cases': len(HOLDOUT), 'negative_cases': len(NEGATIVES),
              'candidate_seconds': round(perf_counter() - started, 3), 'experiments': {}}
    for name in values:
        results = []
        for value in values[name]:
            settings = replace(default, **{name: value})
            hits, false, count = 0, 0, 0
            details = {}
            for ident, expected, ranked in measurements:
                urls = select(kb, policy, ranked, settings)
                hit = bool(expected.intersection(urls))
                hits += hit
                false += not expected and bool(urls)
                count += len(urls)
                details[ident] = {'hit': hit if expected else None, 'selected': len(urls), 'urls': urls}
            results.append({'value': value, 'hits': hits, 'negative_admissions': false,
                            'average_chunks': round(count / len(cases), 2), 'cases': details})
        report['experiments'][name] = results
        print(name, [(r['value'], r['hits'], r['negative_admissions'], r['average_chunks']) for r in results], flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
