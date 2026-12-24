# Postmortem: network partition to the LLM gateway (game day)

**Date:** 24 Dec 2026 (night, IST) · **Type:** planned fault injection on the demo cluster · **Status:** closed
**Blameless:** this write-up is about the system and the process, not people.

## Summary

To test the new `/v1/ask` SLOs end to end, a Kubernetes NetworkPolicy blocked all traffic to the LiteLLM gateway, so rag-api could not reach the model. Every question waited for the 60 s upstream timeout and returned **502**.

The first attempt **did not alert**: the SLO rules matched no data because of a Prometheus label clash (details below). After a one-line fix in Git, a second run fired **both critical SLO alerts**, which reached Discord. Removing the policy restored normal answers.

## Impact

Synthetic traffic only (6 parallel clients for 7 minutes per run; no real users).

| Measure | Value (second run) |
|---|---|
| Error ratio, 5-minute window (peak) | **100%** (SLO: 99% non-5xx) |
| Requests slower than 20 s, 5-minute window (peak) | **100%** (SLO: 95% within 20 s) |
| Alerts fired | `RagAskAvailabilityFastBurn`, `RagAskLatencyFastBurn` (both critical) |
| Discord notifications | 4 sent, 0 failed |

## Timeline (IST)

| Time | Event |
|---|---|
| ≈ 03:45 | Cluster created with the llm node pool; all 5 SLO alerts and the dashboard confirmed loaded |
| ≈ 04:03 | Baseline: 12-question evaluation, all answers successful, slowest 12.5 s |
| ≈ 04:06 | Fault injected: NetworkPolicy `chaos-block-litellm` denies all ingress to LiteLLM; 6 clients send questions for 7 minutes |
| 04:06–04:13 | 24 requests return 502 and are counted by rag-api, but **no alert fires** |
| ≈ 04:26 | Check: no active alerts, no recorded SLO ratios, 0 Discord notifications |
| ≈ 04:29 | Diagnosis: stored series carry `endpoint="http"`; the app's `endpoint="/v1/ask"` had been renamed to `exported_endpoint` |
| ≈ 04:33 | Fix pushed (`3c22c89`: `honorLabels: true` on the rag-api ServiceMonitor); Argo CD hard refresh applies it; query for `endpoint="/v1/ask"` now returns 200 and 502 series |
| 04:36:42 | Second load run starts (fault still in place) |
| 04:36–04:55 | Both fast-burn alerts fire; peak error and slow ratios 100%; 4 Discord notifications (exact firing times were not recorded) |
| ≈ 04:57 | NetworkPolicy removed; three questions answered with 200 in 7.8 s, 1.1 s and 1.1 s |
| ≈ 05:20 | Cluster destroyed; nothing left billing |

## Root cause

- **The outage** was injected on purpose: a NetworkPolicy with an empty ingress list drops all traffic to the gateway pods. Cilium enforces it, and Argo CD does not remove it because it is not in Git.
- **Why the first run did not alert:** rag-api labels its metrics `endpoint="/v1/ask"`. The Prometheus Operator also adds a target label called `endpoint` (the ServiceMonitor port name, `http`) to every scraped series. When labels clash, Prometheus keeps its own and renames the scraped one to `exported_endpoint`. The SLO rules filter on `endpoint="/v1/ask"`, so they matched nothing and every ratio stayed empty.
- The **promtool unit tests passed** because they feed series straight into the rules; they never go through a real scrape, so they cannot see target labels.

## What went well

- The fault did not fight GitOps: a NetworkPolicy outside Git, instead of scaling a Deployment that Argo CD self-heal would restore within seconds.
- Checking "is anything recorded at all?" (`max_over_time` of the ratio) found the problem in minutes instead of waiting for alerts that could never fire.
- The fix was one line, shipped through Git and applied by Argo CD.
- Once data flowed, the burn-rate alerts and the Discord route behaved exactly as designed.

## What went wrong

- The SLO rules were never checked against real scraped data before the game day.
- The `watch` command used to follow alerts had a broken filter and showed nothing, which cost about 15 minutes.
- With a 60 s upstream timeout, an unreachable gateway turns every request into a one-minute wait before the error.
- The alerts have no runbook link, unlike the aks-sre-platform alerts.

## Action items

| # | Action | Type | Status |
|---|---|---|---|
| 1 | Keep the app's `endpoint` label: `honorLabels: true` on the rag-api ServiceMonitor | Fix | **Done** (`3c22c89`), then replaced by action 2 |
| 2 | Rename the metric label to `route`, so it can never clash with target labels, and drop `honorLabels` | Prevent | **Done**: label is the matched route template (bounded values) |
| 3 | Before trusting new SLO rules, query the recorded ratio on live data (`max_over_time(...)`), not just unit tests | Process | **Done** (in this write-up and the README) |
| 4 | Fail fast: a short connect timeout (e.g. 5 s) to upstreams, keeping 60 s for generation | Prevent | **Done, verified live** (re-run below): every error returned in under 10 s instead of 60 s |
| 5 | Runbook for the `RagAsk*` alerts, linked from each alert | Respond | **Done**: [docs/runbooks/rag-api-slo.md](../runbooks/rag-api-slo.md), `runbook_url` on all 5 alerts |
| 6 | Record alert state changes with timestamps (shared with aks-sre-platform action 3) | Detect | **Done**: [`aks-sre-platform/scripts/alert-timeline.sh`](https://github.com/ved2278/aks-sre-platform/blob/main/scripts/alert-timeline.sh) prints exact firing start/end times from Prometheus' `ALERTS` series |

## Re-run after the fixes (24 Dec, ≈ 06:00–06:20 IST)

Same fault (NetworkPolicy blocking LiteLLM), with the new rag-api image (`route` label, 5 s connect timeout).

| Measure | First game day | Re-run |
|---|---|---|
| Time to a 502 | 60 s (upstream timeout) | under 10 s for **100%** of requests |
| Failed requests recorded | 24 (first run) | 117 |
| Alerts fired | availability **and** latency fast burn | **availability only** |
| Discord notifications | 4 | 1 |
| Pods restarted | 0 | 0 |

- Failing fast changed what the outage looks like: errors still burn the availability budget, but answers no longer wait a minute, so the latency SLO is untouched and on-call gets one clear signal instead of two.
- The new `route` label was scraped and matched by the rules with no `honorLabels` workaround.
- Two notes on the test itself: the first probe returned 200 in 0.05 s because the fresh cluster had no documents, so rag-api answered "I don't know" without calling the model (ingest first); and the `kubectl port-forward` used for load dropped partway, so later requests never reached the cluster. The recorded 117 errors are from before it dropped.

## Lessons

1. **Unit tests prove the logic of an alert, not that it sees data.** Both are needed: promtool tests in CI, and one live check of the recorded series.
2. **Label names are an interface.** `endpoint`, `namespace`, `pod`, `service` and `job` are reserved in practice by the Prometheus Operator; application metrics should not reuse them.
3. **Inject faults the platform will not undo.** With self-healing GitOps, change something outside Git, and remove it afterwards.
