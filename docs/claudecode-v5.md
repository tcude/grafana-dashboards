# Claude Code + Codex — Unified v5

[ConfigMap](../applications/claudecode-unified-v5.yaml) · [Generator and rates](../tools/claudecode_v5.py) · [Synthetic tests](../tools/verify_claudecode_v5.py) · [v4 measurement details](claudecode-v4.md)

![Unified v5 in local Grafana 12.3.1 with synthetic data](claudecode-v5-preview.png)

The Applications folder has a separate dashboard UID `claude-code-unified-v5`. It uses the existing dedicated `vm-claude` datasource. No collection changes are required. The default range is 30 days, with a five-minute refresh.

## Reading the dashboard

Orange represents Claude Code, blue represents Codex and purple combines observed usage. The combined total sums whichever tools reported. Tokenizers differ. A missing series shows **No samples**. Check the first sample in the selection and the ages in **Telemetry** before comparing plans. The last sample covers all models over 14 days. Silence may mean an idle or disconnected client, and Claude can repeat idle counters.

- **Unknown machine** contains older untagged traffic without a unique installation match at range end. The matching rule uses the preceding 14 days of tagged Claude session counters. Unknowns contribute to totals. The machine and class filters can isolate them.
- **Claude sessions** count distinct session IDs with positive usage. Input includes regular input, cache writes and cache reads. Session starts include resumes. Session time can overlap. Claude has no request counter here.
- **Codex turns** count completed usage observations. The total uses only the total category. Cached input and reasoning output are subsets. HTTP attempts can include retries and can be absent for WebSocket traffic. See Diagnostics for those attempts.
- **Cache** measures the fraction of input tokens read from cache. No positive input means no percentage. Missing reads with measured input count as zero.
- **Water** illustrates the v2 assumption of 1 mL per 1,000 tokens across both tools, including cache reads. The editable factor multiplies observed tokens divided by 1,000. Each mL converts to 0.000264172 US gallons. This scenario has no measured provider water data.

## API value and plan comparisons

Each monthly price defaults to $100. The plan line equals the monthly amount multiplied by selected seconds divided by 2,592,000. Estimated savings subtract that fee from observed API value. The multiple divides API value by the fee. A negative result means observed API value falls below the comparison fee. Filters reduce usage while the fee stays fixed for the time range. Partial telemetry and unsupported models can understate value. Neither feed contains an invoice.

**Claude** uses the client's own USD counter for the comparison. It can include Haiku 5.5 even when the independent list-price check skips that model because the request-level tier is unavailable. Expand **Price coverage** to compare [Claude standard prices](https://platform.claude.com/docs/en/about-claude/pricing) for 5-minute and 1-hour writes by category and model. Context suffixes use the base model rates. New or unsupported models stay in usage totals.

**Codex** uses [standard short-context prices](https://developers.openai.com/api/docs/pricing) and [GPT-6.2 Astra rates](https://developers.openai.com/api/docs/models/gpt-6.2-astra) as of 2026-12-14. The generator lists each supported model. It charges ordinary input after subtracting reads and writes, then adds read, 30-minute write and output charges. See [prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching). The comparison assumes standard speed and short prompts. Long contexts, retention, service tiers and discounts can change the cost. The model and machine must have input and output samples. Missing cache categories are treated as zero. **Outside API estimate** counts tokens excluded from the estimate.

**Cache Δ** models the additional API cost of paying ordinary input rates for cache traffic. It includes the write premium at 5 minutes for Claude and 30 minutes for Codex. The API values already reflect caching. Adding this difference to subscription savings would double count the benefit.

## Query checks

Claude uses per-series counter increases before summation. As in v4, the first observed value is counted from zero, which can overstate work for late first exports. A sparse synthetic series on VictoriaMetrics 1.147.0 exposed double counting when a long instant rollup was split for caching. An identity aggregation retaining every non-name label keeps that calculation in one window. The test covers a long sparse counter with caching enabled. Codex sums additive batches once.

Grafana aligns chart ticks to the step. Hidden variables calculate the step and seconds from the last tick to the selected end. Each lookback moves forward by that offset, so a recent batch appears in the last bucket. For a range ending at 15:30 UTC the daily point at midnight includes the 24 hours ending at 15:30. Ranges up to two hours use minutes, up to 48 hours use hours, longer ranges use days. An irregular selection can include part of an earlier bucket at its left edge. Use the instant cards for exact selection boundaries.

Edit the generator, then regenerate and validate from the repository root. The query suite uses PyYAML and disposable VictoriaMetrics in Docker.

```sh
python3 -B tools/claudecode_v5.py
python3 -B tools/claudecode_v5.py --check
python3 -B tools/verify_claudecode_v5.py
kubectl create --dry-run=client --validate=false -f applications/claudecode-unified-v5.yaml -o name
```
