"""Read rendered Kubernetes YAML on stdin; write each PrometheusRule spec to /tmp/rules/<name>.yaml
and check that every Grafana dashboard ConfigMap holds valid JSON."""
import json
import pathlib
import sys

import yaml

out = pathlib.Path("/tmp/rules")
out.mkdir(parents=True, exist_ok=True)
rules = dashboards = 0
for doc in yaml.safe_load_all(sys.stdin):
    if not isinstance(doc, dict):
        continue
    if doc.get("kind") == "PrometheusRule":
        rules += 1
        (out / f"{doc['metadata']['name']}.yaml").write_text(yaml.safe_dump(doc["spec"]))
    labels = (doc.get("metadata") or {}).get("labels") or {}
    if doc.get("kind") == "ConfigMap" and labels.get("grafana_dashboard") == "1":
        for key, body in doc["data"].items():
            d = json.loads(body)
            dashboards += 1
            print(f"dashboard {key}: '{d['title']}', {len(d['panels'])} panels")
print(f"{rules} PrometheusRule object(s), {dashboards} dashboard(s)")
sys.exit(0 if rules else 1)
