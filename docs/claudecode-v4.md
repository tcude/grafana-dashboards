# Claude Code + Codex — Unified v4

HL-137 · [Dashboard ConfigMap](../applications/claudecode-unified-v4.yaml) · [Generator and prices](../tools/claudecode_v4.py)

![Local Grafana 12.3.1 preview with simulated data](claudecode-v4-preview.png)

The new dashboard UID is `claude-code-unified-v4`. The three existing dashboards stay available under their own UIDs. Grafana provisions the new file in Applications when Argo CD syncs a revision containing it. Pushing to the watched branch can deploy the dashboard.

## What the numbers mean

- **Coverage** shows age at range end, across models, with a 14-day lookback. Unknown means no sample in that window. Claude can re-export an idle counter. Codex emits usage on completed turns. Silence cannot distinguish an idle client from a disconnected one. Only a measured zero is shown as zero for usage totals.
- **Attribution** uses the machine running the process. The roster assigns dev01 and personal-laptop to personal, work01 and work-laptop to work. Older Claude samples inherit a device only when their installation ID has exactly one tagged machine in the 14 days ending at the selected range end. Untagged installations without a unique match remain unattributed. Diagnostics show their last sample by OS and shortened installation ID. Reinstalling a client can change this ID.
- **Claude** sums counter increases per original series before aggregation. [MetricsQL increase_pure](https://docs.victoriametrics.com/victoriametrics/metricsql/#increase_pure) counts the first observed value from zero. Missing first exports or mid-session label changes can shift prior work into the selected window. Restart clients cleanly when adding device labels. The diagnostics row compares this assumption with ordinary increase.
- **Claude input** includes regular input, cache writes and cache reads. Output is separate. Sessions count distinct IDs with positive token activity after filtering. Starts can include resumes and non-interactive launches. Session time can overlap. Claude has no usable request counter in this store. See [Claude Code telemetry](https://code.claude.com/docs/en/monitoring-usage).
- **Codex** uses the native turn histogram and HTTP request counter. The collector stores additive per-batch gauges. Only the total token category contributes to total usage. Cached input and reasoning output are subsets. Turns can span multiple HTTP attempts. Session IDs, project identifiers and billed amounts are unavailable in this feed. See [Codex telemetry](https://developers.openai.com/codex/config-advanced/).
- **Cache share** is the fraction of input tokens read from cache. An absent cache-read category with measured positive input is treated as zero reads. A missing or zero denominator yields no percentage.
- **Time** uses range-end instant queries for totals. Trend buckets are aligned to Grafana's step. Daily points represent the preceding UTC day at midnight. Edge buckets can include earlier activity or omit a partial day. Use the range cards for reconciliation.
- **Cost** separates Claude's own estimate from two repricings at [standard list rates](https://platform.claude.com/docs/en/about-claude/pricing). Each scenario assumes one cache lifetime for all writes. They are estimates on the priced subset, without tier, speed or geography adjustments. Unpriced tokens stay visible. No invoice, subscription savings or Codex price is inferred.

## Validation and rollout boundary

Run these checks from this repository. The query test uses a disposable Docker instance of VictoriaMetrics v1.147.0 with synthetic data and requires PyYAML. It makes no cluster requests.

```sh
python3 tools/claudecode_v4.py --check
python3 -B tools/verify_claudecode_v4.py
kubectl create --dry-run=client --validate=false -f applications/claudecode-unified-v4.yaml -o name
```

Edit the generator and run `python3 tools/claudecode_v4.py` to regenerate the ConfigMap. The hidden datasource variable is a constant bound to `vm-claude` with URL overrides disabled. Keep it separate from the main metrics store.

The collector accepts native Codex OTLP metrics with delta temporality. Use the machine name from the roster as the Codex OpenTelemetry environment. The collector writes one gauge per batch of additive observations. Claude uses cumulative metrics and explicit device resource attributes. No additional client service is needed.

For each machine, check the last sample, compare input plus output with total tokens and verify the work or personal assignment. Reconcile the four machines and unattributed usage to All. Check for collector drops and duplicates before interpreting sustained silence as idle time.
