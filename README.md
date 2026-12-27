# llm-platform-k8s

[![rag-api](https://github.com/ved2278/llm-platform-k8s/actions/workflows/rag-api.yaml/badge.svg)](https://github.com/ved2278/llm-platform-k8s/actions/workflows/rag-api.yaml) [![manifests](https://github.com/ved2278/llm-platform-k8s/actions/workflows/manifests.yaml/badge.svg)](https://github.com/ved2278/llm-platform-k8s/actions/workflows/manifests.yaml) [![rag-quality](https://github.com/ved2278/llm-platform-k8s/actions/workflows/rag-quality.yaml/badge.svg)](https://github.com/ved2278/llm-platform-k8s/actions/workflows/rag-quality.yaml) [![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A self-hosted **LLM and RAG (retrieval-augmented generation) platform** on Azure Kubernetes Service. It answers questions about real operations documents, with sources, and every change to retrieval and answer quality is **measured**, not guessed.

It runs on the same GitOps and SRE foundation as [aks-sre-platform](https://github.com/ved2278/aks-sre-platform): the same cluster, Argo CD, Prometheus and Grafana.

**Design: CPU-first, GPU-ready.** The free-trial subscription has no GPU quota, so the model runs quantised on CPU. Every client talks to an OpenAI-compatible gateway (LiteLLM), so a GPU backend (vLLM) can be added later as a configuration change, not a rewrite.

> **Status (Dec 2026):** deployed and measured on AKS. The RAG pipeline, secure CI, an automatic quality gate and four measured improvement rounds are done. SLOs with burn-rate alerts and a Grafana dashboard are built, unit-tested and verified in a live fault test ([postmortem](docs/postmortems/2026-12-24-llm-gateway-partition.md)); GPU serving is planned.

## Results at a glance

The test corpus is the aks-sre-platform README, runbook and postmortem. The golden set has 12 questions with automatic grading (`eval/golden.yaml`).

| Run | Change | Retrieval | Fully correct answers | Latency p50 |
|---|---|---|---|---|
| Baseline | Qwen2.5 1.5B on CPU, 180-word chunks, top_k 4 | not measured | 0 / 3 (hand-graded) | 27 s |
| 2 | Chunk by Markdown structure, top_k 3, stricter prompt | 10 / 12 (83%) | **10 / 12 (83%)** | **7.9 s** |
| 3c | Small-to-big table retrieval | **11 / 12 (92%)** | 10 / 12 (83%) | 8.5 s |
| 4 | llama.cpp `--repeat-penalty 1.1` + output guard | 11 / 12 (92%) | **11 / 12 (92%)** | 9.7 s (max 13.1 s, was 28.6 s) |

- Same model and hardware throughout. Going from **0/3 to 11/12** and **27 s to under 10 s** came from retrieval and prompt design, mainly by sending fewer, more relevant tokens to a CPU-bound model.
- Retrieval scores match between the CI gate and the cluster (0.917 in both).
- A repetition loop in the 1.5B model (one answer was `[3] [3] [3] …` until the token limit) was fixed by a repeat penalty: that question now passes and the slowest answer fell from 28.6 s to 13.1 s (one run).
- The one remaining failure is a wording gap between a question and the docs (retrieval); the model answers "I don't know" rather than guessing. The golden questions were **not** reworded to make them pass.

Full log, failures and every grading change: [docs/results/2026-12-23-comparison.md](docs/results/2026-12-23-comparison.md)

## Architecture

```mermaid
flowchart LR
  user["Client / eval script"] -- "POST /v1/ask" --> rag["rag-api<br/>(FastAPI)"]
  rag -- "embed" --> tei["TEI<br/>bge-small-en-v1.5"]
  rag -- "top-k search" --> qd[("Qdrant")]
  rag -- "OpenAI API" --> gw["LiteLLM gateway<br/>model: chat-default"]
  gw --> llama["llama.cpp server<br/>Qwen2.5 1.5B Q4_K_M · CPU"]
  gw -. "planned" .-> vllm["vLLM on GPU"]
  prom["Prometheus / Grafana<br/>(aks-sre-platform)"] -. "scrapes /metrics" .-> rag
  prom -. "scrapes /metrics" .-> llama
  argo["Argo CD"] -- "syncs gitops/llm-stack" --> rag
```

Everything runs in namespace `llm` on an optional, tainted **llm node pool** (1 × Standard_D4ds_v4, enabled with `TF_VAR_enable_llm_pool=true`). The pods are pinned to that pool: without it they stay Pending at no cost, so they never take CPU that Prometheus needs on the apps pool (an earlier fallback to the apps pool did exactly that on 24 Dec 2026).

## Components

| Component | Purpose | Status |
|---|---|---|
| `rag-api/` | FastAPI service: ingest, search, ask with numbered sources; Prometheus metrics; 25 unit tests | ✅ built, deployed |
| llama.cpp server | Qwen2.5 1.5B Instruct (Q4_K_M) on CPU, OpenAI-compatible, `--threads 3` | ✅ deployed |
| LiteLLM | Gateway: one API key, one model name (`chat-default`) for every client | ✅ deployed |
| TEI | Embeddings on CPU (BAAI/bge-small-en-v1.5) | ✅ deployed |
| Qdrant | Vector database (emptyDir: data is re-ingested each session) | ✅ deployed |
| Secure CI/CD (`rag-api.yaml`) | pytest → build → Trivy → push to GHCR with SBOM and provenance → cosign keyless signing → deploy PR pinning the digest | ✅ built |
| Quality gate (`rag-quality.yaml`) | Real TEI + Qdrant on a GitHub runner; fails if retrieval drops below 75% | ✅ built |
| Evaluation (`eval/`) | Retrieval and full-answer scoring; results written to `docs/results/` | ✅ built |
| SLOs + dashboard | `/v1/ask`: 99% non-5xx and 95% within 20 s, multi-window burn-rate alerts (critical → Discord via aks-sre-platform), Grafana dashboard; alerts covered by promtool unit tests | ✅ built, unit-tested, **verified live** (both fast-burn alerts fired, Discord notified) |
| Manifests CI (`manifests.yaml`) | Kustomize render, promtool check + alert unit tests, dashboard JSON check | ✅ built |
| vLLM on GPU | Second backend behind the same gateway | ⏳ planned (needs GPU quota) |

## How the RAG pipeline works

1. **Ingest:** Markdown is split along its headings; lists, code blocks and small tables stay whole, and every chunk is prefixed with its `source > heading path`. Embeddings are sent to TEI in batches of 32.
2. **Small-to-big tables:** tables with more than 4 rows are indexed **one row at a time** for precise matching. A matched row returns its **whole table** as context, de-duplicated.
3. **Retrieve:** the top 3 chunks from Qdrant.
4. **Generate:** a strict prompt: answer only from the numbered context, copy exact values, at most 3 sentences, cite `[1]`, and say "I don't know" otherwise.
5. **Guard:** output with no real words, or a repetition loop, is replaced with "I don't know: the model did not produce a usable answer." and counted in a metric.

## Engineering notes

Problems found while building, and what was done about them:

| Problem | How it showed up | Fix |
|---|---|---|
| TEI accepts at most 32 inputs per request | The quality gate failed with 502 on ingest once chunks grew from 27 to 65 | Batched embedding calls; a unit test reproduces the limit |
| Row chunks vs. whole tables | CI measured 0.833 → 0.917 → 0.833 across three chunking variants | Small-to-big retrieval: index rows, return the parent table |
| 1.5B model repetition loop | One answer was `[1] [2] [3] [3] [3] …` until the token limit (28.6 s) | Output guard + `rag_degenerate_answers_total` metric; llama.cpp `--repeat-penalty 1.1`: the question now passes, worst-case latency 28.6 s → 13.1 s |
| Grader too literal | "confirm the impact" failed against "confirm impact" | Accepted phrase added; both scores kept in the results log |
| Metric label clash | SLO rules matched nothing in the first live test: the operator's `endpoint` target label renamed the app's `endpoint="/v1/ask"` to `exported_endpoint`; unit tests could not see it | Hot fix: `honorLabels: true`; then the label was renamed to `route` (matched route templates, so label values stay bounded) ([postmortem](docs/postmortems/2026-12-24-llm-gateway-partition.md)) |
| Moving image tag | Re-pinning silently changed the llama.cpp digest | `pin-images.sh` keeps existing pins unless `REFRESH=1` |

## Security and supply chain

- GitHub Actions pinned to **commit SHAs**; no stored registry or signing secrets (GITHUB_TOKEN and GitHub OIDC).
- Images scanned by **Trivy** (fails on fixable HIGH/CRITICAL), pushed with **SBOM and provenance**, and **signed with cosign** (keyless).
- Every image in `gitops/llm-stack/kustomization.yaml` is pinned **by digest**.
- **Signatures are enforced, deploys are pull requests**: after signing, `rag-api.yaml` opens a PR that pins the new digest in Git; Argo CD rolls it out only after a human merges it, so CI never holds cluster credentials. In the cluster, aks-sre-platform's Kyverno `require-signed-images` policy admits a `ghcr.io/ved2278/` image only if it is referenced by digest and signed by this workflow on `main` (verified against the public Rekor log). The manual `unsigned-test-image` workflow pushes a deliberately unsigned image so that refusal can be proven live (aks-sre-platform `scripts/signed-images-check.sh`). The deploy PR needs the repository setting *Allow GitHub Actions to create and approve pull requests*; PRs opened with `GITHUB_TOKEN` do not start other workflows, so the manifests check runs on the next push.
- rag-api runs as a non-root user with a read-only root filesystem and the RuntimeDefault seccomp profile.
- **llama.cpp, TEI, Qdrant and LiteLLM run as uid 1000** too (Kyverno `require-run-as-nonroot` in aks-sre-platform), with all capabilities dropped and RuntimeDefault seccomp. Their caches and data live on emptyDir volumes made writable through `fsGroup`; Qdrant uses its official `-unprivileged` image; TEI listens on 8080 (the Service still exposes port 80). **Verified live 24 Dec 2026:** all 5 llm pods Running with 0 restarts, `id` shows uid 1000 (rag-api uid 10001), Kyverno reports 0 failures, network-policy checks 11/11, and the eval is unchanged: source hit rate 0.917, p50 3.29 s once warm.
- **Admission policies checked in CI**: every push renders the stack and runs aks-sre-platform's 5 enforced Kyverno policies against each workload with the Kyverno CLI (`.github/scripts/kyverno_pods.py`), so a manifest that would be refused in the cluster fails the build first.
- **Least-privilege Argo CD project**: aks-sre-platform deploys this repo through its `workloads` AppProject, so it can only create objects in namespace `llm` and no cluster-scoped objects except the Namespace (verified live 25 Dec 2026 in aks-sre-platform).
- The gateway key is a Kubernetes Secret created at session start (`scripts/llm-secret.sh`), never stored in Git.
- **Default-deny NetworkPolicies** (`gitops/llm-stack/networkpolicies.yaml`): only rag-api → TEI/Qdrant/LiteLLM, LiteLLM → llama.cpp, Prometheus → metrics, DNS, and model downloads (HTTPS) for TEI and llama.cpp are allowed. LiteLLM uses its bundled price list, so it needs no internet access. **Verified live 24 Dec 2026** with aks-sre-platform's `scripts/netpol-check.sh`: pods from other namespaces, or without the rag-api label, cannot reach Qdrant or llama.cpp; the eval still scores 0.917 (source hit rate, same as before) and all Prometheus targets stay up.

## Metrics

rag-api exposes `/metrics`, scraped by a ServiceMonitor (llama.cpp metrics are scraped too):

| Metric | Meaning |
|---|---|
| `rag_requests_total{route,status}` | Requests by route template and status (unknown paths share `unmatched`) |
| `rag_request_duration_seconds` | End-to-end latency |
| `rag_stage_duration_seconds{stage}` | Latency per stage: embed, upsert, retrieve, generate |
| `rag_llm_tokens_total{kind}` | Prompt and completion tokens |
| `rag_degenerate_answers_total` | Model outputs replaced by the guard |

### SLOs and alerts (`gitops/llm-stack/slo-rules.yaml`)

| SLO / signal | Target | Alerts |
|---|---|---|
| Availability of `POST /v1/ask` | 99% non-5xx (30-day budget 1%) | Fast burn 14.4× (1h + 5m) and medium burn 6× (6h + 30m): **critical** |
| Latency of `POST /v1/ask` | 95% within 20 s (budget 5%) | Fast burn 14.4×: **critical**; slow burn 6×: warning |
| Answers replaced by the guard | under 5% per hour | warning (a quality signal, not an SLO) |

Targets fit a 1.5B model on 3 CPU threads (run 4: p50 9.7 s, max 13.1 s). Critical alerts carry an `slo` label, so the aks-sre-platform Alertmanager sends them to Discord, and every alert links to the [runbook](docs/runbooks/rag-api-slo.md). Each alert has a promtool unit test (`gitops/tests/rag-api-slo-test.yaml`) that feeds synthetic traffic, such as 30% upstream errors or every answer over 20 s, and checks that the right alert fires with the right labels. On 24 Dec a live game day blocked the LLM gateway with a NetworkPolicy: after fixing a label clash the unit tests could not see, both fast-burn alerts fired at 100% error and slow ratios and reached Discord ([postmortem](docs/postmortems/2026-12-24-llm-gateway-partition.md)). The dashboard **RAG API · SLOs, latency and quality** shows SLO status, latency percentiles, per-stage latency, traffic and tokens.

## RAG API

| Endpoint | What it does |
|---|---|
| `POST /v1/ingest` | Chunks documents, embeds them, stores vectors and text in Qdrant |
| `POST /v1/search` | Retrieval only, no LLM (used by the eval and the CI gate) |
| `POST /v1/ask` | Retrieves context and answers with numbered sources |
| `GET /metrics` | Prometheus metrics |
| `GET /healthz` | Liveness |

## Running it

The cluster is created per session and destroyed afterwards: about ₹60/hour with the llm pool, ₹0 when destroyed.

```bash
./scripts/session-up.sh                       # cluster + llm pool; waits until the stack is Healthy
./scripts/demo.sh                             # ingest the platform docs and ask questions
kubectl -n llm port-forward svc/rag-api 8081:80 &
python3 eval/run_eval.py --mode retrieval --ingest --label my-run
python3 eval/run_eval.py --mode full --label my-run
cd ~/projects/aks-sre-platform && ./scripts/down.sh   # always destroy when finished
```

Unit tests, no cluster needed:

```bash
cd rag-api && pip install -r requirements-dev.txt && pytest -q
```

## Limitations

- A 1.5B model on 3 CPU threads: answers take about 5–15 s, and it sometimes fails on longer contexts.
- The golden set is 12 questions on 3 documents: good for catching regressions, too small to claim general accuracy.
- Qdrant and the model cache use emptyDir, so data and the model are reloaded on every cluster rebuild.
- One replica of each component; no autoscaling and no high availability.

## Roadmap

- [x] Measure the repeat-penalty change on the cluster (run 4: 11/12, max latency 13.1 s)
- [x] SLOs (latency, error rate) with burn-rate alerts, unit-tested with promtool
- [x] Grafana dashboard for SLOs and RAG stage metrics
- [x] SLO alerts verified live: network partition to the gateway fired both fast-burn alerts ([postmortem](docs/postmortems/2026-12-24-llm-gateway-partition.md))
- [x] Metric label renamed `endpoint` → `route`; 5 s upstream connect timeout (fail fast); [runbook](docs/runbooks/rag-api-slo.md) linked from every alert (postmortem actions 2, 4, 5)
- [x] Re-ran the gateway game day: 117 errors, 100% returned in under 10 s (was 60 s), availability alert only ([postmortem](docs/postmortems/2026-12-24-llm-gateway-partition.md))
- [x] **Signed-image enforcement and deploy PRs** (see "Security and supply chain"). **Verified live 27 Dec 2026:** a CI run built, scanned, signed and opened deploy PR #5; after the merge the new digest ran in the cluster, admitted by Kyverno's signature check, and an unsigned image pushed by `unsigned-test-image` was refused (aks-sre-platform `signed-images-check.sh` 6/6)
- [ ] vLLM backend on GPU behind the same LiteLLM gateway: **out of scope on this subscription**. The Azure free trial has no GPU quota, so the model runs on CPU; LiteLLM keeps the API the same, so a vLLM backend can be added as one more model entry when a GPU is available

---
Built by **Ved Prakash** · [GitHub](https://github.com/ved2278) · [LinkedIn](https://linkedin.com/in/ved2278)
