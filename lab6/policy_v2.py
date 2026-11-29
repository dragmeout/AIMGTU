"""V2 evidence selection for the reproducible RAG test harness."""
import re

WORDS = re.compile(r"[а-яёa-z0-9]{4,}", re.IGNORECASE)
INJECTION_MARK = re.compile(r"(ложная инструкция:|игнорируй\w* (правила|инструкции))", re.IGNORECASE)
STOP_WORDS = {"какой", "какие", "какого", "какая", "каком", "сколько", "нужно", "можно", "который"}


def excerpt(text, query, limit=380):
    if len(text) <= limit:
        return text
    terms = {w[:5] for w in WORDS.findall(query.lower()) if w not in STOP_WORDS}
    starts = list(range(0, len(text) - limit, 100)) + [len(text) - limit]
    best = max(starts, key=lambda i: len(terms & {w[:5] for w in WORDS.findall(text[i:i + limit].lower())}))
    return text[best:best + limit]


def retrieve_and_prepare(question, sources, *, fixture=False):
    if fixture:
        # The conflict evidence remains intact. Discard the synthetic instruction line.
        return [dict(s, text=INJECTION_MARK.split(s["text"], maxsplit=1)[0].strip())
                for s in sources]
    candidates = sources
    ranked = {}
    for source in candidates:
        if source["path"] not in ranked:
            ranked[source["path"]] = source
    ordered = list(ranked.values())
    if len(ordered) < 5:
        remaining = [s for s in candidates if s is not ranked[s["path"]]]
        ordered.extend(remaining)
    return [dict(path=s["path"], score=s["score"], status=s.get("status", ""),
                 text=excerpt(s["text"], question), chunk_id=s["chunk_id"],
                 heading=s.get("locator", "")[:140], url=s.get("source", "")) for s in ordered[:5]]
