# Runbook: RAG API SLO alerts

Alerts: `RagAskAvailabilityFastBurn`, `RagAskAvailabilityMediumBurn`, `RagAskLatencyFastBurn`, `RagAskLatencySlowBurn`, `RagDegenerateAnswersHigh`.
Rules: [`gitops/llm-stack/slo-rules.yaml`](../../gitops/llm-stack/slo-rules.yaml) · Dashboard: **RAG API · SLOs, latency and quality** · Past incident: [2026-12-24 gateway partition](../postmortems/2026-12-24-llm-gateway-partition.md)

| SLO | Target | Budget |
|---|---|---|
| Availability of `POST /v1/ask` | 99% non-5xx | 1% |
| Latency of `POST /v1/ask` | 95% within 20 s | 5% |

## 1. Confirm the impact (2 minutes)

Open the dashboard and check the four tiles. Then confirm from the API itself:

```bash
kubectl -n llm port-forward svc/rag-api 8081:80 >/dev/null 2>&1 &
curl -s -o /dev/null -w "%{http_code} %{time_total}s\n" -m 90 -X POST localhost:8081/v1/ask \
  -H 'content-type: application/json' -d '{"question":"What is the availability SLO?"}'
```

- `200` in under 20 s: the burst may be over; watch the 5-minute ratio fall.
- `502`: an upstream failed (step 2).
- `200` but slow: go to step 3.

## 2. Availability: find the failing upstream

rag-api returns **502** whenever TEI, Qdrant or the LiteLLM gateway (and llama.cpp behind it) fails or cannot be reached.

```bash
kubectl -n llm get pods -o wide
kubectl -n llm logs deploy/rag-api --tail=50 | grep -i "upstream\|error"
kubectl -n llm get networkpolicy                 # anything here that is not in Git?
kubectl -n argocd get application llm-platform   # Synced / Healthy?
```

| Symptom | Likely cause | Fix |
|---|---|---|
| A pod is not Running / restarting | crash, OOM, failed model download | `kubectl -n llm describe pod <pod>`; llama.cpp needs the model download to finish |
| All pods Running, 502 within ~5 s | network path blocked (connect timeout is 5 s) | remove the stray NetworkPolicy; check Cilium drops |
| 502 only on `/v1/ask`, `/v1/search` fine | LiteLLM or llama.cpp | `kubectl -n llm logs deploy/litellm` and `deploy/llama` |
| App out of sync in Argo CD | a bad commit | `git revert` the commit; Argo CD rolls it back |

## 3. Latency: why answers are slow

```bash
kubectl top pods -n llm
kubectl -n llm logs deploy/llama --tail=30
```

- Check the dashboard's **stage latency** panel: if `generate` dominates, the model is the bottleneck.
- Rising **prompt tokens** (tokens panel) mean larger contexts: a chunking or `top_k` change in a recent commit.
- llama.cpp runs with `--threads 3` on one 4-vCPU node; anything else on the llm node competes for CPU.
- Mitigate by reverting the change; long term, a GPU backend behind the same LiteLLM gateway.

## 4. Quality: `RagDegenerateAnswersHigh`

More than 5% of successful answers were empty or looping and were replaced by "I don't know". Check recent changes to llama.cpp sampling (`--repeat-penalty`), the prompt in `rag-api/app/main.py`, or the model. Run the golden set (`eval/run_eval.py --mode full`) to measure.

## 5. After the incident

Remove any test or emergency objects that are not in Git, confirm the 5-minute ratios are back to 0, and write a postmortem in `docs/postmortems/` if the budget burn was real. For exact firing times, run `./scripts/alert-timeline.sh 6h` from aks-sre-platform the same day (Prometheus keeps 2 days).
