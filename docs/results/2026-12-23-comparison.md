# Results log: Qwen2.5 1.5B on CPU

All runs on AKS `aks-sre`, llm pool 1 × Standard_D4ds_v4 (4 vCPU, 16 GB), llama.cpp `--threads 3`, embeddings BAAI/bge-small-en-v1.5 (TEI), Qdrant. Corpus: aks-sre-platform README, runbook, postmortem.

| Run | Chunking | top_k | Prompt | Questions | Retrieval | Fully correct | Latency p50 / max |
|---|---|---|---|---|---|---|---|
| 1 · baseline (23 Dec, morning) | 180-word windows (15 chunks) | 4 | original | 3, hand-graded | not measured | **0 / 3 (0%)** | 27.2 s / 28.9 s |
| 2 · markdown (23 Dec, afternoon) | markdown sections (27 chunks) | 3 | strict, ≤3 sentences | 12, automatic | 10 / 12 (83%) | 9 / 12 (75%) as graded; **10 / 12 (83%)** after grader fix* | **7.9 s** / 24.6 s |
| 3 · table rows | + one chunk per row for tables > 4 rows | 3 | same | 12 | CI result pending | next session | next session |

\* `runbook-first-step` answered "First, confirm the impact … by checking the burn-rate and any restarts", which is correct. The golden set required the exact phrase "confirm impact"; the extra "the" failed it. Fixed by adding "confirm the impact" as an accepted phrase. Both numbers are kept here so the change is visible.

## Run 2 failures

| Question | Stage | Why |
|---|---|---|
| gameday-duration | retrieval | "≈ 2 h 35 min" is one row of the postmortem's Impact table; the whole-table chunk did not rank in the top 3 |
| logs-collector | retrieval | "Grafana Alloy (logs)" is one row of the README's 7-row "What it shows" table; the runbook (which mentions Loki queries) ranked higher |
| runbook-first-step | grading | see note above |

## Run 3 change

Tables with more than 4 data rows are indexed one row at a time, each with the table header and the section path, so a single fact in a large table becomes its own searchable chunk. Retrieval is measured for free by the `rag-quality` CI gate before any cluster time is spent.

## What the numbers say

- Chunking along document structure and a stricter prompt took the same model from 0/3 to 10/12 and cut median latency about 3×, mainly by sending fewer, more relevant prompt tokens to a CPU-bound model.
- With retrieval right, the 1.5B model answers factual questions well; remaining errors were retrieval misses, not generation.
