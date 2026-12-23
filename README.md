# llm-platform-k8s

A self-hosted **LLM and RAG serving platform** on Azure Kubernetes Service, built on the same GitOps and SRE foundation as [aks-sre-platform](https://github.com/ved2278/aks-sre-platform).

**Design: CPU-first, GPU-ready.** The free-trial subscription has no GPU quota, so models run quantised on CPU today. Every client talks to an OpenAI-compatible gateway (LiteLLM), so moving to GPU serving (vLLM) later is a configuration change, not a rewrite.

> **Status (Dec 2026): in progress.** Built: the RAG API (Python/FastAPI) with tests, Dockerfile and a secure CI pipeline. Next: model serving, embeddings, vector database and gateway on AKS via Argo CD.

## Components

| Component | Purpose | Status |
|---|---|---|
| `rag-api/` | FastAPI service: ingest documents, answer questions with sources, Prometheus metrics | ✅ built, 12 tests |
| CI (`.github/workflows/rag-api.yaml`) | pytest → build → Trivy scan → push to GHCR → cosign keyless signing, no stored secrets | ✅ built |
| llama.cpp server | Quantised model on CPU, OpenAI-compatible API | ⏳ next |
| LiteLLM | Gateway: API keys, rate limits, metrics, backend switching | ⏳ next |
| TEI | Embeddings on CPU | ⏳ next |
| Qdrant | Vector database | ⏳ next |
| LLM SLOs | Latency and error-rate SLOs on the existing Prometheus/Grafana | ⏳ planned |
| RAG evaluation gate | Answer-quality checks in CI | ⏳ planned |
| vLLM on GPU | Same gateway, GPU backend | ⏳ planned (needs paid GPU quota) |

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
