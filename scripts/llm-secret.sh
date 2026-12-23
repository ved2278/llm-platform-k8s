#!/usr/bin/env bash
# Creates the gateway API key as a Kubernetes Secret (never stored in Git). Safe to rerun.
set -euo pipefail
kubectl create namespace llm --dry-run=client -o yaml | kubectl apply -f -
if kubectl -n llm get secret litellm-master-key >/dev/null 2>&1; then
  echo "Secret litellm-master-key already exists"
else
  kubectl -n llm create secret generic litellm-master-key --from-literal=key="sk-$(openssl rand -hex 24)"
  echo "Created secret litellm-master-key"
fi
