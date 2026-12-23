# Results log: Qwen2.5 1.5B on CPU

All runs on AKS `aks-sre`, llm pool 1 × Standard_D4ds_v4 (4 vCPU, 16 GB), llama.cpp `--threads 3`, embeddings BAAI/bge-small-en-v1.5 (TEI), Qdrant. Corpus: aks-sre-platform README, runbook, postmortem.

| Run | Chunking | top_k | Prompt | Questions | Retrieval | Fully correct | Latency p50 / max |
|---|---|---|---|---|---|---|---|
| 1 · baseline (23 Dec, morning) | 180-word windows (15 chunks) | 4 | original | 3, hand-graded | not measured | **0 / 3 (0%)** | 27.2 s / 28.9 s |
| 2 · markdown (23 Dec, afternoon) | markdown sections (27 chunks) | 3 | strict, ≤3 sentences | 12, automatic | 10 / 12 (83%) | 9 / 12 (75%) as graded; **10 / 12 (83%)** after grader fix* | **7.9 s** / 24.6 s |
| 3a · table rows (CI) | + one chunk per row for tables > 4 rows, whole table dropped (65 chunks) | 3 | same | 12 | 11 / 12 (92%) | not run | not run |
| 3b · rows + whole table (CI) | rows **and** the whole table indexed (71 chunks) | 3 | same | 12 | 10 / 12 (83%) | not run | not run |
| 3c · small-to-big (23 Dec, evening) | rows indexed; a matched row returns its whole table, de-duplicated (65 chunks) | 3 | same | 12 | **11 / 12 (92%)** (CI and cluster agree) | 10 / 12 (83%) | 8.5 s / 28.6 s |
| 4 · repeat penalty (24 Dec, night) | same as 3c; llama.cpp `--repeat-penalty 1.1`; output guard active | 3 | same | 12 | 11 / 12 (92%) | **11 / 12 (92%)** | 9.7 s / **13.1 s** |

\* `runbook-first-step` answered "First, confirm the impact … by checking the burn-rate and any restarts", which is correct. The golden set required the exact phrase "confirm impact"; the extra "the" failed it. Fixed by adding "confirm the impact" as an accepted phrase. Both numbers are kept here so the change is visible.

## Run 2 failures

| Question | Stage | Why |
|---|---|---|
| gameday-duration | retrieval | "≈ 2 h 35 min" is one row of the postmortem's Impact table; the whole-table chunk did not rank in the top 3 |
| logs-collector | retrieval | "Grafana Alloy (logs)" is one row of the README's 7-row "What it shows" table; the runbook (which mentions Loki queries) ranked higher |
| runbook-first-step | grading | see note above |

## Run 3: table chunking, measured in CI

Retrieval for each variant was measured by the `rag-quality` CI gate (real TEI + Qdrant on a GitHub runner, ₹0) before any cluster time was spent.

| Variant | gameday-duration | logs-collector | node-sizes | Score |
|---|---|---|---|---|
| 2 · whole tables only | ❌ | ❌ | ✅ | 0.833 |
| 3a · rows only | ✅ | ✅ | ❌ | 0.917 |
| 3b · rows + whole tables | ❌ | ❌ | ✅ | 0.833 |
| 3c · small-to-big | ✅ | ✅ | ❌ | 0.917 |

- **3a** fixed the two single-fact questions but lost `node-sizes`, which needs two rows of the cost table at once.
- **3b** indexed both; with top_k 3 the larger whole-table chunks out-ranked the row chunks, so the two fixes were lost again.
- **3c** (parent-document / small-to-big retrieval) indexes only rows and returns the parent table as context, so a matched row brings its neighbours with it.

**Remaining miss, `node-sizes`:** the README states the VM sizes only in the cost table ("System node, Standard_D2ds_v4") and in the architecture diagram; no sentence says "the system node pool uses …". The question's wording ("VM sizes … node pools") ranks the "What it shows" row about the isolated system pool and the repository-layout block higher. This is a wording gap between the question and the documents, not a bug. The golden question was deliberately **not** reworded to pass, to avoid tuning the test set to the system.

Also found by the gate: after row chunking the corpus grew from 27 to 65 chunks and ingest failed with 502, because TEI accepts at most 32 inputs per request. rag-api now embeds in batches of 32.

## What the numbers say

- Chunking along document structure and a stricter prompt took the same model from 0/3 to 10/12 and cut median latency about 3×, mainly by sending fewer, more relevant prompt tokens to a CPU-bound model.
- With retrieval right, the 1.5B model answers factual questions well; remaining errors were retrieval misses, not generation.

## Run 3c failures (full answers)

| Question | Stage | What happened |
|---|---|---|
| node-sizes | retrieval | Correct chunk not retrieved; the model answered **"I don't know."** instead of guessing, which is the intended behaviour |
| logs-collector | generation | The right table was retrieved, but the model fell into a repetition loop: `[1] [2] [3] [3] [3] …` until the 256-token limit (28.6 s, the slowest question) |

Retrieval improved (83% → 92%) and `gameday-duration` is now answered correctly, but full-answer accuracy stayed at 83% because one retrieval fix was offset by one generation failure.

**Changes after Run 3c (measured in Run 4, below):**
- llama.cpp now runs with `--repeat-penalty 1.1`, a mild, standard setting against repetition loops.
- rag-api detects degenerate output (no real words, or a loop where fewer than 20% of tokens are distinct) and returns "I don't know: the model did not produce a usable answer." instead. Each case is counted in `rag_degenerate_answers_total`, so it shows up in Prometheus rather than reaching users silently.

The guard does not make a wrong answer right; it stops garbage from being presented as an answer.

## Run 4: repeat penalty, measured

| | Run 3c | Run 4 |
|---|---|---|
| Fully correct | 10 / 12 (83%) | **11 / 12 (92%)** |
| `logs-collector` | ❌ repetition loop, 28.6 s | ✅ correct, 10.6 s |
| Latency p50 / max | 8.5 s / 28.6 s | 9.7 s / **13.1 s** |
| Answers replaced by the guard | n/a | 0 (`rag_degenerate_answers_total 0`) |

- The repetition loop did not recur and `logs-collector` is answered correctly. Without the loop running to the 256-token limit, the worst-case latency fell by more than half.
- The median rose by about 1 s. With 12 questions and one run per setting, that is within normal run-to-run variation; it is recorded, not explained away.
- This is **one run**. It shows the loop is no longer reproducible on this golden set, not that it can never happen; the guard and its metric stay in place for that reason.
- The remaining failure, `node-sizes`, is the known retrieval wording gap described above.
