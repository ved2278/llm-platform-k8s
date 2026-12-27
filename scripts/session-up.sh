#!/usr/bin/env bash
# Brings up the cluster WITH the llm pool and waits until the LLM stack is really ready.
# It never destroys anything: run aks-sre-platform/scripts/down.sh yourself when finished.
set -euo pipefail
cd ~/projects/aks-sre-platform
TF_VAR_enable_llm_pool=true ./scripts/up.sh
~/projects/llm-platform-k8s/scripts/llm-secret.sh
./scripts/agent-secrets.sh   # give Project 1's AI incident agent the LiteLLM key (it is created just above)

echo "Waiting for Argo CD to create the llm-platform app..."
for _ in $(seq 1 60); do kubectl -n argocd get application llm-platform >/dev/null 2>&1 && break; sleep 10; done
echo "Waiting for llm-platform to be Healthy (model download can take ~5-10 min)..."
kubectl -n argocd wait application/llm-platform --for=jsonpath='{.status.health.status}'=Healthy --timeout=25m
for d in qdrant tei llama litellm rag-api; do kubectl -n llm rollout status deploy/$d --timeout=15m; done
kubectl -n llm get pods -o wide
echo; echo "READY. Next: ~/projects/llm-platform-k8s/scripts/demo.sh   (cluster is billing ~Rs 60/hour)"
