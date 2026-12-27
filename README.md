# llm-platform-k8s

[![rag-api](https://github.com/ved2278/llm-platform-k8s/actions/workflows/rag-api.yaml/badge.svg)](https://github.com/ved2278/llm-platform-k8s/actions/workflows/rag-api.yaml) [![manifests](https://github.com/ved2278/llm-platform-k8s/actions/workflows/manifests.yaml/badge.svg)](https://github.com/ved2278/llm-platform-k8s/actions/workflows/manifests.yaml) [![rag-quality](https://github.com/ved2278/llm-platform-k8s/actions/workflows/rag-quality.yaml/badge.svg)](https://github.com/ved2278/llm-platform-k8s/actions/workflows/rag-quality.yaml) [![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**A self-hosted LLM and RAG (retrieval-augmented generation) platform on Azure Kubernetes Service.** It answers questions about real operations documents, cites its sources, and every change to retrieval and answer quality is **measured**, not guessed.

It runs on the GitOps and SRE foundation of [aks-sre-platform](https://github.com/ved2278/aks-sre-platform) (Project 1): the same cluster, Argo CD, Prometheus, Grafana, Alertmanager and Kyverno. Project 1's AI incident agent uses this platform's model to diagnose alerts, so no incident data leaves the cluster.

**Design: CPU-first, GPU-ready.** The free-trial subscription has no GPU quota, so the model runs quantised on CPU. Every client talks to an OpenAI-compatible gateway (LiteLLM), so a GPU backend can be added as one more model entry rather than a rewrite.

> **Status (27 Dec 2026): complete for this subscription.** Deployed and measured on AKS: RAG pipeline, four measured quality rounds, an automatic quality gate, SLOs verified in a live fault test, and a signed supply chain with deploy pull requests, verified live. GPU serving is out of scope here (no GPU quota on the Azure free trial).

## Contents

1. [Overview](#1-overview) · 2. [Business problem](#2-business-problem) · 3. [Objectives](#3-objectives) · 4. [Key features](#4-key-features) · 5. [Technology stack](#5-technology-stack)
6. [Architecture](#6-architecture) · 7. [End-to-end workflow](#7-end-to-end-workflow) · 8. [Repository structure](#8-repository-structure)
9. [Prerequisites](#9-prerequisites) · 10. [Setup](#10-step-by-step-setup) · 11. [Local development](#11-local-development) · 12. [Azure deployment](#12-azure-deployment) · 13. [Kubernetes deployment](#13-kubernetes-deployment)
14. [CI/CD](#14-cicd) · 15. [Monitoring and observability](#15-monitoring-and-observability) · 16. [Security](#16-security) · 17. [Results and evidence](#17-results-and-evidence)
18. [Configuration](#18-configuration-and-environment-variables) · 19. [Troubleshooting](#19-troubleshooting) · 20. [Testing](#20-testing) · 21. [Cost](#21-cost) · 22. [Limitations and future improvements](#22-limitations-and-future-improvements) · 23. [Links](#23-links)

## 1. Overview

- **rag-api** (FastAPI, this repository) ingests Markdown, retrieves the most relevant chunks from Qdrant, and asks the model for a short answer with numbered sources.
- **TEI** creates the embeddings, **Qdrant** stores the vectors, **llama.cpp** serves **Qwen2.5-1.5B-Instruct (Q4_K_M)** on CPU, and **LiteLLM** puts one OpenAI-compatible API and one model name (`chat-default`) in front of it.
- A **golden set of 12 questions** with automatic grading measures retrieval and answers; a **CI quality gate** runs the retrieval part on every change.
- Two **SLOs** with burn-rate alerts, a Grafana dashboard and a runbook; the alerts were proven in a live game day.
- **Supply chain:** tests, Trivy, SBOM and provenance, cosign keyless signing, and a deploy pull request that pins the new digest. Project 1's Kyverno admits the image only if this workflow signed it.

## 2. Business problem

Teams want to ask questions of their own runbooks and documents, but:

- Sending internal documents and incident data to an outside AI service is often **not allowed**.
- Self-hosting a model looks like it needs **expensive GPUs**.
- Without measurement, prompt and retrieval changes are **guesswork**, and answer quality silently gets worse.
- An LLM service is still a service: it needs **SLOs, alerts, security and safe releases** like any other.

This project shows a self-hosted, measured and secured RAG service that runs on a single 4-vCPU CPU node.

## 3. Objectives

| Objective | How it is met |
|---|---|
| Keep data in the cluster | Self-hosted embeddings, vector database and model; default-deny network policies |
| Run without a GPU | Quantised 1.5B model on llama.cpp, retrieval designed to send fewer, better tokens |
| Measure quality | Golden set with automatic grading; results kept in `docs/results/` |
| Stop regressions | Retrieval quality gate in CI (fails below 75%) |
| Operate it like production | SLOs, burn-rate alerts, dashboard, runbook, postmortem |
| Secure supply chain | Trivy, SBOM, provenance, cosign keyless signing, Kyverno signature check, deploys as PRs |
| Stay portable | OpenAI-compatible gateway: swapping the model backend is configuration |

## 4. Key features

- **Structure-aware chunking:** Markdown is split along headings; lists, code blocks and small tables stay whole; every chunk carries its `source > heading path`.
- **Small-to-big tables:** large tables are indexed one row at a time, and a matched row returns its whole table as context.
- **Strict, cited answers:** at most 3 sentences, numbered sources, "I don't know" when the context lacks the answer.
- **Output guard:** an answer with no real words or a repetition loop is replaced and counted in a metric.
- **Measured improvement:** from 0/3 to **11/12** fully correct answers and from 27 s to **under 10 s** median latency on the same model and hardware.
- **SLOs:** `POST /v1/ask` 99% non-5xx and 95% within 20 s, fast and medium burn-rate alerts to Discord via Project 1.
- **Signed images and deploy PRs:** CI never holds cluster credentials; Argo CD deploys what a human merged.

## 5. Technology stack

| Layer | Tools (versions as pinned in this repository) |
|---|---|
| API | Python 3.12, FastAPI, httpx, prometheus-client, uvicorn |
| Embeddings | Hugging Face Text Embeddings Inference `cpu-1.10`, model BAAI/bge-small-en-v1.5 |
| Vector database | Qdrant v1.21.0 (unprivileged image) |
| Model serving | llama.cpp server, Qwen2.5-1.5B-Instruct GGUF Q4_K_M, 3 threads, context 4096 |
| Gateway | LiteLLM (`main-stable`, pinned by digest) |
| Platform | AKS, Argo CD, Kustomize, kube-prometheus-stack, Kyverno (from Project 1) |
| CI/CD | GitHub Actions, Docker Buildx, Trivy, GHCR, cosign (Sigstore, keyless) |
| Testing | pytest, promtool, Kyverno CLI, ShellCheck, retrieval and full-answer evaluation |

## 6. Architecture

```mermaid
flowchart LR
  client["Client / eval script<br/>(port-forward)"] -- "POST /v1/ask" --> rag["rag-api<br/>FastAPI"]
  agent["sre-agent<br/>(Project 1)"] -- "chat completions" --> gw
  rag -- "embed" --> tei["TEI<br/>bge-small-en-v1.5"]
  rag -- "top-3 search" --> qd[("Qdrant")]
  rag -- "OpenAI API" --> gw["LiteLLM gateway<br/>model: chat-default"]
  gw --> llama["llama.cpp server<br/>Qwen2.5 1.5B Q4_K_M · CPU"]
  prom["Prometheus / Grafana / Alertmanager<br/>(Project 1)"] -. "scrapes /metrics" .-> rag
  prom -. "scrapes /metrics" .-> llama
  argo["Argo CD (Project 1)"] -- "syncs gitops/llm-stack" --> rag
  gha["GitHub Actions"] -- "signed image" --> ghcr[("GHCR")]
  gha -- "deploy PR (digest)" --> repo["this repository"]
  repo --> argo
  ghcr --> rag
```

### Architecture explanation

| Component | Role | Notes |
|---|---|---|
| `rag-api` | Ingest, search, ask; Prometheus metrics | Built in this repository; uid 10001, read-only root filesystem |
| TEI | Embeddings | Batches of up to 32 inputs per request |
| Qdrant | Vector database | emptyDir: documents are re-ingested each session |
| llama.cpp | Model server, OpenAI-compatible, `/metrics` | Downloads the GGUF model at start into an emptyDir cache |
| LiteLLM | Gateway, one API key and one model name for every client | Uses its bundled price list, so it needs no internet access |
| llm node pool | 1 × Standard_D4ds_v4, tainted `workload=llm:NoSchedule` | Created by Project 1 with `TF_VAR_enable_llm_pool=true`. All pods are pinned to it: without the pool they stay Pending at no cost, so they never take CPU from Prometheus on the apps pool |

## 7. End-to-end workflow

**A question:**

1. `POST /v1/ask` → rag-api embeds the question with TEI.
2. Qdrant returns the top 3 chunks; a matched table row brings its whole table.
3. rag-api sends a strict, numbered-context prompt to LiteLLM → llama.cpp.
4. The output guard checks the answer; the response contains the answer, the numbered sources with scores, and token usage.
5. Prometheus records the request, each stage's latency and the tokens.

**A code change:**

```mermaid
sequenceDiagram
  autonumber
  participant Dev as Engineer
  participant CI as GitHub Actions
  participant GHCR as GHCR + Rekor
  participant Repo as this repository
  participant Argo as Argo CD
  participant Kyv as Kyverno
  Dev->>Repo: push to main (rag-api/**)
  CI->>CI: pytest, build, Trivy (fail on fixable HIGH/CRITICAL)
  CI->>GHCR: push with SBOM + provenance, cosign keyless signature
  CI->>Repo: pull request pinning the new digest
  Dev->>Repo: review and merge
  Repo->>Argo: sync gitops/llm-stack
  Argo->>Kyv: new pod
  Kyv->>GHCR: verify signature from this workflow on main
  Kyv-->>Argo: admitted
```

## 8. Repository structure

```
rag-api/                 FastAPI service, Dockerfile, unit tests (pytest)
  app/main.py            endpoints, prompt, output guard, metrics
  app/chunking.py        Markdown-aware chunking and small-to-big tables
  app/clients.py         TEI, Qdrant and LiteLLM clients
  app/config.py          settings from environment variables
eval/                    golden set (golden.yaml) and evaluation script (run_eval.py)
gitops/llm-stack/        Kustomize stack deployed by Project 1's Argo CD: workloads, network policies,
                         ServiceMonitors, SLO rules, Grafana dashboard; images pinned by digest
gitops/tests/            promtool unit tests for the SLO alerts
scripts/                 session-up.sh, demo.sh, llm-secret.sh, pin-images.sh
docs/results/            every measured evaluation run and the comparison log
docs/runbooks/           rag-api SLO runbook
docs/postmortems/        LLM gateway game day (24 Dec 2026)
.github/workflows/       rag-api (supply chain), rag-quality (quality gate), manifests (render + policy checks),
                         unsigned-test-image (manual, for proving signature enforcement)
```

## 9. Prerequisites

- A working [aks-sre-platform](https://github.com/ved2278/aks-sre-platform) setup (its sections 9 and 10): Azure subscription, Cloud Shell, Terraform state and the persistent layer. Both repositories cloned side by side in `~/projects/`.
- **4 free vCPU of Dv4 quota** for the llm node pool (system 2 + apps 4 + llm 4 = the 10 vCPU trial quota).
- For local development: Python 3.12 and Docker.
- For the supply chain in a fork: GitHub Actions enabled, and the repository setting **Allow GitHub Actions to create and approve pull requests** turned on (Settings → Actions → General).

## 10. Step-by-step setup

```bash
cd ~/projects
git clone https://github.com/ved2278/aks-sre-platform.git
git clone https://github.com/ved2278/llm-platform-k8s.git

./llm-platform-k8s/scripts/session-up.sh   # cluster + llm pool, LiteLLM key, waits until all 5 deployments are ready
./llm-platform-k8s/scripts/demo.sh         # ingest Project 1's docs and ask three questions

# measure
kubectl -n llm port-forward svc/rag-api 8081:80 &
cd llm-platform-k8s
python3 -m pip install -r eval/requirements.txt
python3 eval/run_eval.py --mode retrieval --ingest --label my-run   # retrieval hit rate
python3 eval/run_eval.py --mode full --label my-run                 # full answers (about 2 min on CPU)

# always destroy when finished
cd ~/projects/aks-sre-platform && ./scripts/down.sh
```

`session-up.sh` never destroys anything. The model download takes about 5–10 minutes on a new cluster. Results are written to `docs/results/<date>-<label>.{md,json}`.

## 11. Local development

**Unit tests (no services needed):**

```bash
cd rag-api
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest -q            # 28 tests: chunking, endpoints, guard, metrics, upstream errors (all upstreams faked)
```

**Retrieval end to end with real TEI and Qdrant** (the same recipe the `rag-quality` workflow runs; no model needed):

```bash
docker run -d --name qdrant -p 6333:6333 qdrant/qdrant:v1.21.0
docker run -d --name tei -p 8080:80 -e MODEL_ID=BAAI/bge-small-en-v1.5 ghcr.io/huggingface/text-embeddings-inference:cpu-1.10
until curl -sf localhost:8080/health; do sleep 5; done           # first start downloads the model
cd rag-api && EMBED_URL=http://localhost:8080 QDRANT_URL=http://localhost:6333 uvicorn app.main:app --port 8081 &
cd .. && python3 eval/run_eval.py --mode retrieval --ingest --label local --out /tmp/results
```

`POST /v1/ask` also needs an OpenAI-compatible model endpoint: set `LLM_BASE_URL`, `LLM_MODEL` and `LLM_API_KEY` (section 18).

## 12. Azure deployment

Nothing in this repository creates Azure resources. Project 1's Terraform adds the llm node pool (`Standard_D4ds_v4`, Central India) when `TF_VAR_enable_llm_pool=true`, which `session-up.sh` sets, and removes it with the cluster in `down.sh`. Images live in GitHub Container Registry, not ACR, to avoid an idle registry charge.

## 13. Kubernetes deployment

Project 1's Argo CD Application `llm-platform` (sync wave 3) renders `gitops/llm-stack/` with Kustomize into namespace `llm`, through the least-privilege `workloads` AppProject: it may only create objects in `llm` and no cluster-scoped objects except the Namespace.

| Object | Count |
|---|---|
| Deployments: qdrant, tei, llama, litellm, rag-api | 5 |
| Services | 5, one per component |
| ConfigMaps | 2: the LiteLLM config and the Grafana dashboard |
| NetworkPolicies | 7: default deny, DNS, and one allow-list per component |
| ServiceMonitors | rag-api and llama.cpp |
| PrometheusRule | SLO recording rules and alerts |

To deploy a change, commit it to `gitops/llm-stack/`; Argo CD applies it. To update third-party images, run `scripts/pin-images.sh` (keeps existing pins unless `REFRESH=1`) and commit the result.

## 14. CI/CD

| Workflow | Trigger | Steps |
|---|---|---|
| `rag-api.yaml` | changes in `rag-api/**` | pytest → build → Trivy (fail on fixable HIGH/CRITICAL) → push to GHCR with SBOM and provenance (not on pull requests) → cosign keyless signing → pull request pinning the new tag and digest in `gitops/llm-stack/kustomization.yaml` |
| `rag-quality.yaml` | changes in `rag-api/**` or `eval/**`, or manual | Real TEI + Qdrant as job services, the rag-api from the commit, retrieval eval on the golden set against the pinned corpus; fails below 75%. A manual run can read Project 1's docs from another branch or commit (`docs_ref`), to measure a docs change before it is merged |
| `manifests.yaml` | every push and PR | Kustomize render, alert-rule extraction and dashboard JSON check, `promtool check rules` and unit tests, and every workload run through Project 1's enforced Kyverno policies with the Kyverno CLI (25 checks), ShellCheck |
| `unsigned-test-image.yaml` | manual | Pushes a deliberately unsigned image under this name, to prove the cluster refuses it |

No stored secrets: GHCR uses the built-in `GITHUB_TOKEN`, cosign uses GitHub's OIDC identity. All actions are pinned to commit SHAs. Pull requests opened with `GITHUB_TOKEN` do not start other workflows, so the manifests check on a deploy PR runs on the next push.

## 15. Monitoring and observability

rag-api exposes `/metrics`, scraped by a ServiceMonitor (llama.cpp's metrics are scraped too):

| Metric | Meaning |
|---|---|
| `rag_requests_total{route,status}` | Requests by route template and status (unknown paths share `unmatched`) |
| `rag_request_duration_seconds` | End-to-end latency |
| `rag_stage_duration_seconds{stage}` | Latency per stage: embed, upsert, retrieve, generate |
| `rag_llm_tokens_total{kind}` | Prompt and completion tokens |
| `rag_degenerate_answers_total` | Model outputs replaced by the guard |

**SLOs and alerts** (`gitops/llm-stack/slo-rules.yaml`):

| SLO / signal | Target | Alerts |
|---|---|---|
| Availability of `POST /v1/ask` | 99% non-5xx (30-day budget 1%) | Fast burn 14.4× (1h + 5m) and medium burn 6× (6h + 30m): **critical** |
| Latency of `POST /v1/ask` | 95% within 20 s (budget 5%) | Fast burn 14.4×: **critical**; slow burn 6×: warning |
| Answers replaced by the guard | under 5% per hour | warning (a quality signal, not an SLO) |

Targets fit a 1.5B model on 3 CPU threads (run 4: p50 9.7 s, max 13.1 s). Critical alerts carry an `slo` label, so Project 1's Alertmanager sends them to Discord; every alert links to the [runbook](docs/runbooks/rag-api-slo.md). The Grafana dashboard **RAG API · SLOs, latency and quality** shows SLO status, latency percentiles, per-stage latency, traffic and tokens.

## 16. Security

- **Data stays in the cluster:** embeddings, vectors and generation are all self-hosted.
- **Non-root everywhere:** rag-api runs as uid 10001 with a read-only root filesystem; llama.cpp, TEI, Qdrant and LiteLLM run as uid 1000; all capabilities dropped, RuntimeDefault seccomp. Caches and data are emptyDir volumes made writable through `fsGroup`.
- **Default-deny NetworkPolicies** (`gitops/llm-stack/networkpolicies.yaml`): only rag-api → TEI/Qdrant/LiteLLM, LiteLLM → llama.cpp, Project 1's sre-agent → LiteLLM, Prometheus → metrics, DNS, and HTTPS model downloads for TEI and llama.cpp.
- **Secrets:** the LiteLLM master key is generated at session start (`scripts/llm-secret.sh`) as a Kubernetes Secret, never in Git.
- **Admission policies checked before merge:** CI runs every workload through Project 1's Kyverno policies, so a manifest the cluster would refuse fails the build first.
- **Supply chain:** actions pinned to SHAs; images by digest; Trivy; SBOM and provenance; cosign keyless signing; in the cluster, Kyverno `require-signed-images` admits a `ghcr.io/ved2278/` image only if it is referenced by digest and signed by this repository's `rag-api` workflow on `main` (checked against the public Rekor log).
- **Prompt safety:** the model answers only from the numbered context; the guard replaces unusable output.

## 17. Results and evidence

The test corpus is Project 1's README, runbook and postmortem, pinned to one commit (`docs_ref` in `eval/golden.yaml`) so that scores stay comparable. The golden set has 12 questions with automatic grading.

| Run | Change | Retrieval | Fully correct answers | Latency p50 |
|---|---|---|---|---|
| Baseline | Qwen2.5 1.5B on CPU, 180-word chunks, top_k 4 | not measured | 0 / 3 (hand-graded) | 27 s |
| 2 | Chunk by Markdown structure, top_k 3, stricter prompt | 10 / 12 (83%) | **10 / 12 (83%)** | **7.9 s** |
| 3c | Small-to-big table retrieval | **11 / 12 (92%)** | 10 / 12 (83%) | 8.5 s |
| 4 | llama.cpp `--repeat-penalty 1.1` + output guard | 11 / 12 (92%) | **11 / 12 (92%)** | 9.7 s (max 13.1 s, was 28.6 s) |

- Same model and hardware throughout: the gains came from retrieval and prompt design, mainly by sending fewer, more relevant tokens to a CPU-bound model.
- Retrieval scores match between the CI gate and the cluster (0.917 in both).
- The one remaining failure is a wording gap between a question and the docs; the model answers "I don't know" rather than guessing. The golden questions were **not** reworded to make them pass.
- **Corpus sensitivity (measured 27 Dec 2026):** with the same code, retrieval on nine versions of Project 1's docs from 24 to 27 Dec scored between **0.75 and 0.917**, rising and falling as sections were added (0.917, 0.833, 0.917, 0.75 …), and the failing questions changed between versions. Growing documents put more competing chunks in front of the one that holds the answer; with top 3 retrieval and a small model, a new section anywhere can push it out. So the corpus is pinned to the 24 Dec version (`6936879`), which reproduces the recorded 0.917, and `docs_ref` measures any other version before it is merged. Making retrieval robust to that drift (a re-ranker, hybrid keyword + vector search, or top 5) is the next quality step.
- Full log, failures and every grading change: [docs/results/2026-12-23-comparison.md](docs/results/2026-12-23-comparison.md).

**Verified live:**

| Date | Demonstration | Result |
|---|---|---|
| 24 Dec 2026 | Non-root and network policies | All 5 pods Running with 0 restarts; Kyverno 0 failures; network-policy checks 11/11; eval unchanged (0.917) |
| 24 Dec 2026 | Game day: LLM gateway blocked by a NetworkPolicy | Both fast-burn alerts fired and reached Discord after a metric-label clash was fixed; re-run: 117 errors, all returned in under 10 s (was 60 s) ([postmortem](docs/postmortems/2026-12-24-llm-gateway-partition.md)) |
| 27 Dec 2026 | Signed images and deploy PRs | CI built, scanned, signed and opened [deploy PR #5](https://github.com/ved2278/llm-platform-k8s/pull/5); after the merge Kyverno admitted the new digest after checking its signature; an unsigned image was refused (Project 1 `signed-images-check.sh` 6/6) |
| 27 Dec 2026 | Used by Project 1's AI incident agent | The agent's diagnosis came from this model; it opened a correct revert PR ([aks-sre-platform #26](https://github.com/ved2278/aks-sre-platform/pull/26)) |

There is no permanent live demo: the cluster is created per session. Dashboard screenshots are not in the repository; the numbers above come from the evaluation files, Prometheus and the check scripts.

## 18. Configuration and environment variables

rag-api reads its settings from the environment (`rag-api/app/config.py`):

| Variable | Default | Purpose |
|---|---|---|
| `EMBED_URL` | `http://tei.llm.svc.cluster.local` | TEI address |
| `QDRANT_URL` | `http://qdrant.llm.svc.cluster.local:6333` | Qdrant address |
| `LLM_BASE_URL` | `http://litellm.llm.svc.cluster.local:4000/v1` | OpenAI-compatible endpoint |
| `LLM_MODEL` | `chat-default` | Model name at the gateway |
| `LLM_API_KEY` | empty (set from the `litellm-master-key` Secret in the cluster) | Gateway key |
| `COLLECTION` | `docs` | Qdrant collection |
| `TOP_K` | `3` | Chunks sent to the model |
| `CHUNKER` | `markdown` | `markdown` or `words` |
| `CHUNK_WORDS`, `CHUNK_OVERLAP` | `220`, `30` | Chunk size |
| `EMBED_BATCH` | `32` | TEI's per-request limit |
| `MAX_TOKENS` | `256` | Answer length |
| `UPSTREAM_TIMEOUT_S`, `UPSTREAM_CONNECT_TIMEOUT_S` | `60`, `5` | Fail fast when an upstream is unreachable |

`eval/run_eval.py` options: `--url` (default `http://localhost:8081`), `--mode retrieval|full`, `--ingest`, `--top-k`, `--min-score`, `--label`, `--out`, `--docs-ref` (default: the commit pinned in `eval/golden.yaml`).

## 19. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| llm pods Pending | The llm node pool is off | Start with `scripts/session-up.sh` (sets `TF_VAR_enable_llm_pool=true`) |
| `llm-platform` Healthy takes 10+ minutes | llama.cpp and TEI download their models at start | Wait; `session-up.sh` waits up to 25 minutes |
| `demo.sh`: "rag-api not reachable" | Stack not ready, or a port-forward already on 8081 | `kubectl -n llm get pods`; stop other port-forwards |
| Ingest fails with 502 | TEI accepts at most 32 inputs per request | Keep `EMBED_BATCH=32` |
| An answer like `[3] [3] [3] …` | 1.5B model repetition loop | `--repeat-penalty 1.1` and the output guard (already set) |
| SLO rules match nothing | The operator renamed the app's `endpoint` label to `exported_endpoint` | Fixed: the label is now `route` |
| Deploy PR not opened by CI | Repository setting missing | Enable *Allow GitHub Actions to create and approve pull requests* |
| Pod refused: "must be signed by the llm-platform-k8s rag-api workflow on main" | Image not built by this workflow on `main`, or referenced by tag | Deploy only through the CI deploy PR (digest-pinned) |
| Re-pinning changed a digest unexpectedly | Moving upstream tag | `pin-images.sh` keeps existing pins unless `REFRESH=1` |

## 20. Testing

| Level | What | Where |
|---|---|---|
| Unit | 28 pytest tests with faked upstreams | `rag-api/tests/` |
| Quality | Retrieval gate on every rag-api or eval change; full-answer eval on the cluster | `rag-quality.yaml`, `eval/` |
| Alerts | promtool unit tests: each alert fires on its failure (for example 30% upstream errors or every answer over 20 s) with the right labels | `gitops/tests/rag-api-slo-test.yaml` |
| Policy | Every rendered workload against Project 1's enforced Kyverno policies | `manifests.yaml` |
| Image | Trivy, signature verification at admission | `rag-api.yaml`, Project 1 |
| Live | Game day, network-policy checks, signed-images check | Project 1 scripts |

## 21. Cost

| Item | While running | When destroyed |
|---|---|---|
| Project 1's cluster (system + apps nodes, load balancer) | ≈ ₹37/hour | ₹0 |
| llm node pool, 1 × Standard_D4ds_v4 | ≈ ₹22.67/hour | ₹0 |
| **Total with the llm pool** | **≈ ₹60/hour** | **₹0** |
| GHCR images, GitHub Actions | free for public repositories | free |

A 2-hour LLM session costs about ₹120. A GPU node was not an option on the free trial (no quota) and would cost many times more per hour.

## 22. Limitations and future improvements

**Limitations**

- A 1.5B model on 3 CPU threads: answers take about 5–15 s, and it sometimes fails on longer contexts.
- The golden set is 12 questions on 3 documents: good for catching regressions, too small to claim general accuracy.
- Qdrant and the model cache use emptyDir, so data and the model are reloaded on every cluster rebuild.
- One replica of each component; no autoscaling or high availability.
- Third-party containers have readiness probes but no liveness probes; the rag-api base image is pinned by tag (Trivy scans every build).

**Future improvements**

- A vLLM backend on GPU behind the same LiteLLM gateway, when a subscription with GPU quota is available.
- A larger golden set and an LLM-as-judge score next to the exact-match grading.
- Retrieval that holds up as the documents grow: a re-ranker, hybrid keyword + vector search, or a larger top-k, measured against the current docs with `docs_ref`.
- Persistent storage for Qdrant and the model cache, and more than one replica.
- Liveness probes for the third-party components and a digest-pinned base image.
- Dashboard screenshots captured during the next live session.

## 23. Links

- Repository: https://github.com/ved2278/llm-platform-k8s
- Platform (Project 1): https://github.com/ved2278/aks-sre-platform
- Live demo: none permanent (the cluster is created per session)

---
Built by **Ved Prakash** · [GitHub](https://github.com/ved2278) · [LinkedIn](https://linkedin.com/in/ved2278)
