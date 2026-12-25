"""Turn the rendered llm-stack into a Kyverno CLI test against aks-sre-platform's admission policies.

The platform enforces 5 CEL ValidatingPolicies in namespace llm. This writes, into a work folder:
  pods.yaml          one Pod per Deployment (its pod template, namespace llm)
  values.yaml        namespace labels, so the policies' namespaceSelector matches as in the cluster
  kyverno-test.yaml  expects every pod to PASS every policy
Usage: python3 kyverno_pods.py <rendered.yaml> <platform policy dir> <work dir>
"""
import pathlib
import sys

import yaml

POLICIES = ["disallow-privileged", "disallow-host-namespaces", "require-requests",
            "disallow-latest-tag", "require-run-as-nonroot"]

rendered, policy_dir, work = (pathlib.Path(a).resolve() for a in sys.argv[1:4])
work.mkdir(parents=True, exist_ok=True)
pods = []
for doc in yaml.safe_load_all(rendered.read_text()):
    if isinstance(doc, dict) and doc.get("kind") in ("Deployment", "StatefulSet", "DaemonSet"):
        tpl = doc["spec"]["template"]
        pods.append({"apiVersion": "v1", "kind": "Pod",
                     "metadata": {"name": doc["metadata"]["name"], "namespace": "llm",
                                  "labels": tpl.get("metadata", {}).get("labels", {})},
                     "spec": tpl["spec"]})
if not pods:
    sys.exit("no workloads found in the rendered manifests")
(work / "pods.yaml").write_text(yaml.safe_dump_all(pods))
(work / "values.yaml").write_text(
    "apiVersion: cli.kyverno.io/v1alpha1\nkind: Values\nnamespaceSelector:\n"
    "  - { name: llm, labels: { kubernetes.io/metadata.name: llm } }\n")
names = [p["metadata"]["name"] for p in pods]
test = {"apiVersion": "cli.kyverno.io/v1alpha1", "kind": "Test", "metadata": {"name": "llm-stack"},
        "policies": [str(policy_dir / f"{p}.yaml") for p in POLICIES],
        "exceptions": [str(policy_dir / "exceptions.yaml")],
        "resources": ["pods.yaml"], "variables": "values.yaml",
        "results": [{"isValidatingPolicy": True, "policy": p, "resources": names, "kind": "Pod", "result": "pass"}
                    for p in POLICIES]}
(work / "kyverno-test.yaml").write_text(yaml.safe_dump(test, sort_keys=False))
print(f"{len(pods)} workloads x {len(POLICIES)} policies = {len(pods) * len(POLICIES)} expected passes")
