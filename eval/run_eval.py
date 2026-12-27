#!/usr/bin/env python3
"""Evaluate the RAG API against eval/golden.yaml.

  --mode retrieval : /v1/search only (no LLM). Hit = an expected source is retrieved AND the retrieved
                     text contains the first required fact. Runs in CI.
  --mode full      : /v1/ask. Correct = every must_include group appears in the answer.
                     Also records source hits, latency and tokens.
Writes docs/results/<date>-<label>.{md,json}; exits 1 if below the given threshold.
"""
import argparse, datetime as dt, json, pathlib, statistics, sys, time

import httpx, yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]


def matches(text: str, groups: list[list[str]]) -> bool:
    t = text.lower()
    return all(any(alt.lower() in t for alt in g) for g in groups)


def doc_url(url: str, ref: str) -> str:
    """Point a golden-doc URL at another branch or commit of aks-sre-platform.

    >>> doc_url("https://raw.githubusercontent.com/ved2278/aks-sre-platform/main/README.md", "main")
    'https://raw.githubusercontent.com/ved2278/aks-sre-platform/main/README.md'
    >>> doc_url("https://raw.githubusercontent.com/ved2278/aks-sre-platform/main/docs/runbooks/x.md", "audit-final-review")
    'https://raw.githubusercontent.com/ved2278/aks-sre-platform/audit-final-review/docs/runbooks/x.md'
    """
    if ref == "main":
        return url
    if not all(c.isalnum() or c in "-_." for c in ref):
        raise SystemExit(f"--docs-ref must be a plain branch name or commit SHA, got {ref!r}")
    return url.replace("/aks-sre-platform/main/", f"/aks-sre-platform/{ref}/", 1)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8081")
    ap.add_argument("--mode", choices=["retrieval", "full"], default="full")
    ap.add_argument("--label", default="run")
    ap.add_argument("--ingest", action="store_true", help="fetch the golden docs and ingest them first")
    ap.add_argument("--top-k", type=int, default=3)
    ap.add_argument("--min-score", type=float, default=0.0, help="fail if hit rate / accuracy is below this")
    ap.add_argument("--out", default=str(ROOT / "docs" / "results"))
    ap.add_argument("--docs-ref", default=None,
                    help="branch or commit of aks-sre-platform to fetch the golden docs from "
                         "(default: docs_ref in eval/golden.yaml, a pinned commit)")
    a = ap.parse_args()

    gold = yaml.safe_load(open(ROOT / "eval" / "golden.yaml"))
    http = httpx.Client(base_url=a.url, timeout=180)

    if a.ingest:
        ref = a.docs_ref or str(gold.get("docs_ref", "main"))
        urls = {name: doc_url(url, ref) for name, url in gold["docs"].items()}
        print("docs:", ", ".join(urls.values()))
        docs = [{"source": name, "text": httpx.get(url, timeout=30, follow_redirects=True).raise_for_status().text}
                for name, url in urls.items()]
        print("ingest:", http.post("/v1/ingest", json={"documents": docs}).raise_for_status().json())

    rows = []
    for item in gold["questions"]:
        t0 = time.perf_counter()
        if a.mode == "retrieval":
            hits = http.post("/v1/search", json={"query": item["q"], "top_k": a.top_k}).raise_for_status().json()["hits"]
            srcs = [h["source"] for h in hits]
            src_ok = any(s in item["sources"] for s in srcs)
            evidence = any(h["source"] in item["sources"] and matches(h["text"], item["must_include"][:1]) for h in hits)
            ok = src_ok and evidence
            rows.append({"id": item["id"], "ok": ok, "source_hit": src_ok, "sources": srcs,
                         "seconds": round(time.perf_counter() - t0, 2)})
        else:
            r = http.post("/v1/ask", json={"question": item["q"], "top_k": a.top_k}).raise_for_status().json()
            srcs = [s["source"] for s in r["sources"]]
            ok = matches(r["answer"], item["must_include"])
            rows.append({"id": item["id"], "ok": ok, "source_hit": any(s in item["sources"] for s in srcs),
                         "sources": srcs, "seconds": round(time.perf_counter() - t0, 2),
                         "prompt_tokens": (r.get("usage") or {}).get("prompt_tokens"),
                         "completion_tokens": (r.get("usage") or {}).get("completion_tokens"),
                         "answer": r["answer"].strip().replace("\n", " ")[:300]})
        print(f"{'PASS' if rows[-1]['ok'] else 'FAIL'}  {item['id']:<20} {rows[-1]['seconds']:>6}s  {rows[-1]['sources']}")

    n = len(rows); score = sum(r["ok"] for r in rows) / n
    secs = [r["seconds"] for r in rows]
    summary = {"label": a.label, "mode": a.mode, "top_k": a.top_k, "questions": n,
               "score": round(score, 3), "source_hit_rate": round(sum(r["source_hit"] for r in rows) / n, 3),
               "latency_p50_s": round(statistics.median(secs), 2), "latency_max_s": max(secs),
               "date": dt.date.today().isoformat()}
    print(json.dumps(summary, indent=2))

    out = pathlib.Path(a.out); out.mkdir(parents=True, exist_ok=True)
    stem = f"{summary['date']}-{a.label}-{a.mode}"  # plain strings: labels may contain dots (e.g. qwen1.5b)
    md_path, json_path = out / f"{stem}.md", out / f"{stem}.json"
    json_path.write_text(json.dumps({"summary": summary, "rows": rows}, indent=2))
    md = [f"# Eval: {a.label} ({a.mode})", "",
          f"Score **{summary['score']:.0%}** · source hit rate {summary['source_hit_rate']:.0%} · "
          f"p50 {summary['latency_p50_s']} s · max {summary['latency_max_s']} s · top_k {a.top_k} · {n} questions", "",
          "| Question | Result | Seconds | Sources |" + (" Answer |" if a.mode == "full" else ""),
          "|---|---|---|---|" + ("---|" if a.mode == "full" else "")]
    for r in rows:
        md.append(f"| {r['id']} | {'✅' if r['ok'] else '❌'} | {r['seconds']} | {', '.join(r['sources'])} |"
                  + (f" {r.get('answer','').replace('|', '/')} |" if a.mode == "full" else ""))
    md_path.write_text("\n".join(md) + "\n")
    print("wrote", md_path)
    return 0 if score >= a.min_score else 1


if __name__ == "__main__":
    sys.exit(main())
