# llm-platform-k8s

A self-hosted **LLM and RAG serving platform** on Azure Kubernetes Service, built on the same GitOps and SRE foundation as [aks-sre-platform](https://github.com/ved2278/aks-sre-platform).

**Design: CPU-first, GPU-ready.** The free-trial subscription has no GPU quota, so models run quantised on CPU today. Every client talks to an OpenAI-compatible gateway (LiteLLM), so moving to GPU serving (vLLM) later is a configuration change, not a rewrite.

> **Status (Dec 2026): in progress.** Built: the RAG API with tests, Dockerfile and a secure CI pipeline (SHA-pinned actions, Trivy, cosign); the full serving stack as Kustomize manifests with images pinned by digest. Next: first end-to-end run on AKS, then LLM SLOs and an evaluation gate.

## Components

| Component | Purpose | Status |
|---|---|---|
| `rag-api/` | FastAPI service: ingest documents, answer questions with sources, Prometheus metrics | ✅ built, unit-tested |
| CI (`.github/workflows/rag-api.yaml`) | pytest → build → Trivy scan → push to GHCR → cosign keyless signing, no stored secrets | ✅ built |
| llama.cpp server | Qwen2.5 1.5B Instruct (Q4_K_M) on CPU, OpenAI-compatible API, Prometheus metrics | 🧩 manifests ready |
| LiteLLM | Gateway: one API key, backend switching (CPU today, vLLM on GPU later) | 🧩 manifests ready |
| TEI | Embeddings on CPU (BAAI/bge-small-en-v1.5) | 🧩 manifests ready |
| Qdrant | Vector database | 🧩 manifests ready |
| RAG evaluation | 12-question golden set, retrieval and full-answer scoring (`eval/`) | ✅ built |
| CI quality gate | Real TEI + Qdrant in GitHub Actions; fails below 75% retrieval hit rate | ✅ built |
| LLM SLOs | Latency and error-rate SLOs on the existing Prometheus/Grafana | ⏳ planned |
| vLLM on GPU | Same gateway, GPU backend | ⏳ planned (needs paid GPU quota) |

## How it runs

- Deployed by **Argo CD** on the [aks-sre-platform](https://github.com/ved2278/aks-sre-platform) cluster (`gitops/apps/llm-platform.yaml` there points at `gitops/llm-stack` here).
- Runs on an optional, tainted **llm node pool** (`TF_VAR_enable_llm_pool=true`), falling back to the apps pool.
- Every image is pinned by **digest** (`scripts/pin-images.sh`); the gateway key is a Kubernetes Secret created at session start (`scripts/llm-secret.sh`), never stored in Git.
- `scripts/demo.sh` ingests the platform's own README, runbook and postmortem, then asks questions about them.

## Results

| Run | Setup | Retrieval | Fully correct | Latency p50 |
|---|---|---|---|---|
| Baseline | Qwen2.5 1.5B CPU, word chunks, top_k 4 | not measured | 0 / 3 | 27 s |
| Markdown chunking + strict prompt | same model, top_k 3 | 10 / 12 (83%) | **10 / 12 (83%)** | **7.9 s** |
| Small-to-big table retrieval | table rows indexed, parent table returned | **11 / 12 (92%)** | 10 / 12 (83%) | 8.5 s |

Retrieval is also measured on every push by the CI quality gate (real embeddings and Qdrant, no cluster). The remaining failures are one wording gap in retrieval and one repetition loop in generation; both are explained, with the follow-up fixes, in the results log.

Details, failures and the grading fix: [docs/results/2026-12-23-comparison.md](docs/results/2026-12-23-comparison.md)

## RAG API

| Endpoint | What it does |
|---|---|
| `POST /v1/ingest` | Chunks documents, embeds them (TEI), stores vectors and text in Qdrant |
| `POST /v1/ask` | Embeds the question, retrieves top-k chunks, asks the LLM to answer only from them, returns the answer with numbered sources |
| `GET /metrics` | Request counts, end-to-end latency, per-stage latency (embed / retrieve / generate), token counts |
| `GET /healthz` | Liveness |

Run the tests locally:

```bash
cd rag-api
pip install -r requirements-dev.txt
pytest -q
```

---
Built by **Ved Prakash** · [GitHub](https://github.com/ved2278) · [LinkedIn](https://linkedin.com/in/ved2278)
