#!/usr/bin/env bash
# End-to-end test: ingest this platform's own docs, then ask questions about them.
set -euo pipefail
kubectl -n llm port-forward svc/rag-api 8081:80 >/dev/null 2>&1 &
PF=$!; trap 'kill $PF 2>/dev/null' EXIT
for i in $(seq 1 20); do curl -sf localhost:8081/healthz >/dev/null && break; sleep 2; done
curl -sf localhost:8081/healthz >/dev/null || { echo "rag-api not reachable - is the llm stack ready?"; exit 1; }
RAW=https://raw.githubusercontent.com/ved2278/aks-sre-platform/main
docs=$(jq -n \
  --arg a "$(curl -s $RAW/README.md)" \
  --arg b "$(curl -s $RAW/docs/runbooks/podinfo-availability.md)" \
  --arg c "$(curl -s $RAW/docs/postmortems/2026-12-22-podinfo-error-budget-burn.md)" \
  '{documents:[{source:"README.md",text:$a},{source:"runbook.md",text:$b},{source:"postmortem.md",text:$c}]}')
echo "== Ingest"; time curl -s -X POST localhost:8081/v1/ingest -H 'content-type: application/json' -d "$docs" | jq .
ask() {
  echo; echo "== Q: $1"
  curl -s -o /tmp/ans.json -w "time_total=%{time_total}s\n" -X POST localhost:8081/v1/ask -H 'content-type: application/json' -d "$(jq -n --arg q "$1" '{question:$q}')"
  jq -r '.answer, (.sources[] | "  [\(.n)] \(.source) (score \(.score))"), "  tokens: \(.usage)"' /tmp/ans.json
}
ask "What is the availability SLO for podinfo and what is its error budget?"
ask "What should I do first when PodinfoAvailabilityBudgetFastBurn fires?"
ask "Why did the game-day fault run for so long, and what actions came out of it?"
