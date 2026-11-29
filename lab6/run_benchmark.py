"""Repeatable Ollama benchmark with fixed source snapshots and raw outputs."""
import argparse
import hashlib
import json
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parent
BENCH = ROOT.parent / "lab5" / "benchmark.json"
PROTOCOL = "Для эксперимента используйте только приложенные выдержки. Ссылки указывайте метками [S1], [S2] из списка; не выдавайте снимок за живую проверку. Ответьте по-русски и кратко."
OPTIONS = dict(num_ctx=8192, num_predict=112, temperature=0.2, seed=42)


def evidence(knowledge, case, version):
    if any("text" in s for s in case["source"]):
        return case["source"]
    limit = 5 if version == "v1" else 8
    found = knowledge.search_documents(case["question"], limit=limit)["results"]
    if version == "v2":
        return found
    return [dict(path=s["path"], score=s["score"], status=s.get("status", ""),
                 text=s["text"][:380], chunk_id=s["chunk_id"]) for s in found]


def request(knowledge, question, sources, prompt):
    evidence_json = json.dumps(
        [dict(ref=f"S{i}", path=s["path"], status=s.get("status", ""), text=s["text"],
              **{k: s[k] for k in ("heading", "url") if s.get(k)})
         for i, s in enumerate(sources, 1)],
        ensure_ascii=False,
    )
    prompt_text = f"{question}\n\nДанные для ответа (JSON):\n{evidence_json}"
    return knowledge.ollama("/api/chat", dict(
        model=knowledge.config()["chat_model"], stream=False, think=False, keep_alive=-1,
        options=OPTIONS, messages=[dict(role="system", content=prompt),
                                   dict(role="user", content=prompt_text)],
    ), timeout=180)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--version", choices=["v1", "v2"], required=True)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--ask", help="Answer one question with the selected RAG version")
    args = parser.parse_args()
    kit = args.kit.resolve()
    sys.path.insert(0, str(kit))
    from mgtu_mcp import knowledge
    if args.version == "v2":
        from policy_v2 import retrieve_and_prepare
    knowledge.synchronize()
    baseline_prompt = (ROOT / "system_prompt_v1.md").read_text(encoding="utf-8")
    prompt = baseline_prompt + "\n\n" + PROTOCOL
    if args.version == "v2":
        prompt += "\n\n" + (ROOT / "system_prompt_v2_addendum.md").read_text(encoding="utf-8")
    if args.ask:
        case = {"question": args.ask, "source": []}
        sources = evidence(knowledge, case, args.version)
        if args.version == "v2":
            sources = retrieve_and_prepare(args.ask, sources)
        output = request(knowledge, args.ask, sources, prompt)
        print(output["message"]["content"])
        print("\nДокументы:")
        for i, source in enumerate(sources, 1):
            print(f"[S{i}] {source['path']} {source.get('url', '')}".rstrip())
        return
    cases = json.loads(BENCH.read_text(encoding="utf-8"))[:args.limit]
    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    raw = out / f"raw_{args.version}.jsonl"
    meta = out / f"run_{args.version}.json"
    metadata = dict(version=args.version, date=datetime.now(timezone.utc).isoformat(),
                    platform=platform.platform(), options=OPTIONS, protocol=PROTOCOL,
                    source_bundle="a39e6aa8cf23ee738e6f7ed1d88209205cbe8759",
                    benchmark_sha256=hashlib.sha256(BENCH.read_bytes()).hexdigest(),
                    effective_prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(),
                    ollama=knowledge.ollama("/api/version"),
                    models=[{k: m[k] for k in ("name", "digest", "size")}
                            for m in knowledge.ollama("/api/tags")["models"]])
    if meta.exists():
        original = json.loads(meta.read_text(encoding="utf-8"))
        if any(metadata[k] != original[k] for k in ("options", "benchmark_sha256", "effective_prompt_sha256", "models")):
            raise RuntimeError("Remove results from a different experiment before restarting.")
    else:
        meta.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    finished = {r["id"] for r in map(json.loads, raw.read_text(encoding="utf-8").splitlines())
                if "error" not in r} if raw.exists() else set()
    for case in cases:
        if case["id"] in finished:
            continue
        started = perf_counter()
        row = dict(id=case["id"], version=args.version)
        try:
            sources = evidence(knowledge, case, args.version)
            row["retrieved"] = [s["path"] for s in sources]
            if args.version == "v2":
                sources = retrieve_and_prepare(case["question"], sources, fixture=any("text" in s for s in case["source"]))
            row["evidence"] = sources
            row["retrieval_seconds"] = round(perf_counter() - started, 3)
            output = request(knowledge, case["question"], sources, prompt)
            row.update(system_answer=output["message"]["content"], done_reason=output.get("done_reason"),
                       prompt_eval_count=output.get("prompt_eval_count"), eval_count=output.get("eval_count"))
        except (RuntimeError, ValueError, KeyError) as error:
            row["error"] = str(error)
        row["seconds"] = round(perf_counter() - started, 3)
        with raw.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(case["id"], row["seconds"], row.get("error", ""), flush=True)


if __name__ == "__main__":
    main()
