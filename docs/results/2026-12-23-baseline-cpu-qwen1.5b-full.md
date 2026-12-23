# Baseline: Qwen2.5 1.5B (Q4_K_M) on CPU, word-window chunking

**Date:** 23 Dec 2026 · **Cluster:** aks-sre, llm pool 1 × Standard_D4ds_v4 (4 vCPU, 16 GB), llama.cpp `--threads 3`
**RAG settings:** 180-word chunks with 30-word overlap, top_k 4, original prompt
**Corpus:** aks-sre-platform README, runbook, postmortem → 15 chunks, ingested in 2.5 s
**Method:** `scripts/demo.sh` (3 questions, graded by hand against the documents)

| Question | Answer (abridged) | Expected | Result | Latency | Tokens (prompt / completion) |
|---|---|---|---|---|---|
| Availability SLO and error budget | 99.5%; "budget not specified" | 99.5%, budget 0.5% of requests | ⚠️ partial | 27.2 s | 1585 / 35 |
| First step when FastBurn fires | "Mitigate" | Confirm impact (runbook step 1) | ❌ wrong | 22.9 s | 1505 / 3 |
| Why the fault ran long, and actions | Cause correct; listed "what went well" as actions | No notification route; actions: Alertmanager receiver, game-day auto-stop, record alert timestamps, uptime reminder | ⚠️ partial | 28.9 s | 1226 / 144 |

**Fully correct: 0 / 3.** Retrieval found the right documents every time (top scores 0.75–0.81); the failures are in chunking (tables and runbook steps split across windows) and in a small model mixing nearby sections.

**Latency** is dominated by prompt processing on CPU: 1,200–1,600 prompt tokens versus 3–144 generated tokens.

## Changes for the next run

1. Markdown-aware chunking: split on headings, keep tables / lists / code whole, prefix each chunk with `source > heading`.
2. top_k 4 → 3 and a stricter prompt (copy exact numbers and step titles, max 3 sentences) to cut prompt tokens.
3. Measure with `eval/run_eval.py` on the 12-question golden set (retrieval and full modes) instead of 3 hand-graded questions.
