#!/usr/bin/env bash
# Resolves each image to an immutable digest and writes it into gitops/llm-stack/kustomization.yaml.
# Run from Cloud Shell (needs access to ghcr.io and Docker Hub). Changes one file; nothing in Azure.
set -euo pipefail
cd "$(dirname "$0")/.."
K=gitops/llm-stack/kustomization.yaml
ACCEPT='application/vnd.oci.image.index.v1+json,application/vnd.docker.distribution.manifest.list.v2+json,application/vnd.oci.image.manifest.v1+json,application/vnd.docker.distribution.manifest.v2+json'

digest() { # registry repo tag -> prints sha256:... or nothing
  local reg=$1 repo=$2 tag=$3 token
  if [ "$reg" = docker.io ]; then
    token=$(curl -s "https://auth.docker.io/token?service=registry.docker.io&scope=repository:$repo:pull" | jq -r .token)
    curl -sI -H "Authorization: Bearer $token" -H "Accept: $ACCEPT" "https://registry-1.docker.io/v2/$repo/manifests/$tag" \
      | awk -F': ' 'tolower($1)=="docker-content-digest"{print $2}' | tr -d '\r'
  else
    token=$(curl -s "https://$reg/token?scope=repository:$repo:pull&service=$reg" | jq -r .token)
    curl -sI -H "Authorization: Bearer $token" -H "Accept: $ACCEPT" "https://$reg/v2/$repo/manifests/$tag" \
      | awk -F': ' 'tolower($1)=="docker-content-digest"{print $2}' | tr -d '\r'
  fi
}

pick() { # name registry repo tag1 tag2 ... -> first tag that exists, with digest
  local name=$1 reg=$2 repo=$3; shift 3
  # Keep an existing pin when its tag is still wanted, so moving tags (e.g. "server") don't change
  # silently. Set REFRESH=1 to re-resolve everything.
  if [ -z "${REFRESH:-}" ] && [ -f "$K" ]; then
    local old ot od
    old=$(awk -v n="$name" '$0=="  - name: "n{f=1;next} f&&$1=="newTag:"{gsub(/"/,"",$2);t=$2} f&&$1=="digest:"{print t" "$2;exit}' "$K")
    ot=${old%% *}; od=${old#* }
    for t in "$@"; do
      if [ -n "$old" ] && [ "$t" = "$ot" ]; then
        echo "  $name -> $t @ $od (kept)" >&2; printf '  - name: %s\n    newTag: "%s"\n    digest: %s\n' "$name" "$t" "$od"; return 0
      fi
    done
  fi
  for t in "$@"; do
    d=$(digest "$reg" "$repo" "$t")
    if [ -n "$d" ]; then echo "  $name -> $t @ $d" >&2; printf '  - name: %s\n    newTag: "%s"\n    digest: %s\n' "$name" "$t" "$d"; return 0; fi
  done
  echo "ERROR: no tag found for $name (tried: $*)" >&2; return 1
}

RAG_SHA=$(gh run list --workflow rag-api --branch main --status success --limit 1 --json headSha -q '.[0].headSha')
[ -n "$RAG_SHA" ] || { echo "No successful rag-api pipeline run found"; exit 1; }

echo "Resolving images..."
BLOCK=$( {
  pick qdrant/qdrant docker.io qdrant/qdrant v1.21.0-unprivileged v1.20.4-unprivileged
  pick ghcr.io/huggingface/text-embeddings-inference ghcr.io huggingface/text-embeddings-inference cpu-1.10 cpu-1.9 cpu-latest
  pick ghcr.io/ggml-org/llama.cpp ghcr.io ggml-org/llama.cpp server
  pick ghcr.io/berriai/litellm ghcr.io berriai/litellm main-v1.115.0-stable v1.115.0-stable main-stable main-latest
  pick ghcr.io/ved2278/rag-api ghcr.io ved2278/rag-api "sha-$RAG_SHA"
} )
python3 - "$K" "$BLOCK" <<'PY'
import sys
path, block = sys.argv[1], sys.argv[2]
s = open(path).read()
head = s.split("\nimages:")[0] + "\n"
open(path, "w").write(head + "images:\n" + block + "\n")
PY
echo "Pinned images in $K:"; sed -n '/^images:/,$p' "$K"
