"""Build the GitOps ConfigMap. Run with --check to detect edits to the generated file."""

import argparse
import json
from pathlib import Path
from textwrap import indent

OUT = Path(__file__).resolve().parents[1] / "applications/claudecode-unified-v4.yaml"
DS = {"type": "prometheus", "uid": "${datasource}"}
CLAUDE = "claude_code_token_usage_tokens_total"
COST = "claude_code_cost_usage_USD_total"
CODEX = "codex_tokens_per_batch"
TURNS = "codex_turns_per_batch"
REQUESTS = "codex_api_requests_per_batch"
MACHINES = {
    "dev01": "personal",
    "personal-laptop": "personal",
    "work01": "work",
    "work-laptop": "work",
    "unattributed": "unattributed",
}
# Learn historical attribution from unambiguous, tagged Claude installations at range end.
# Never publish installation IDs or infer identity from OS or architecture.
# Explicit names take precedence. Class comes from the roster, as in the collector.
# Normalize after rolling up each original series.
CLASS_MAP = ",".join(json.dumps(i) for pair in MACHINES.items() for i in pair)
HISTORY = """  installs = group by(user_id,device_name) (last_over_time(claude_code_session_count_total{device_name=~"dev01|work01|personal-laptop|work-laptop",user_id!=""}[14d] @ end())),
  unique_host = label_copy(installs and on(user_id) (count by(user_id)(installs) == 1),"device_name","history"),
  joined(v) = (v * on(user_id) group_left(history) unique_host) or on(user_id) v,
  named(v) = label_replace(label_join(joined(v),"source_key",":","device_name","history"),"device_name","$1","source_key","^:(.+)$"),
"""
SCOPE = """WITH (
@names@  host(v) = label_replace(named(v),"device_name","unattributed","device_name","^$"),
  classed(v) = label_map(label_copy(host(v),"device_name","device_class"),"device_class",@class_map@),
  scope(v) = label_match(label_match(classed(v),"device_name","^(${machine:regex})$"),"device_class","^(${group:regex})$")
)""".replace("@class_map@", CLASS_MAP)
RANGE = "$__range"
MODEL = 'model=~"${model}"'
ORANGE, BLUE = "#FF9830", "#5794F2"
PANELS = []


def select(metric, extra="", model=True):
    labels = ",".join(x for x in [MODEL if model else "", extra] if x)
    return metric + ("{" + labels + "}" if labels else "")


def roll(metric, extra="", window=RANGE, model=True, fn=None):
    if not fn:
        fn = "sum_over_time" if metric in (CODEX, TURNS, REQUESTS) else "increase_pure"
    return f"scope({fn}({select(metric, extra, model)}[{window}]))"


def total(metric, extra="", by="", **kwargs):
    group = f" by ({by})" if by else ""
    return f"sum{group} ({roll(metric, extra, **kwargs)})"


def codex(kind="total", **kwargs):
    return total(CODEX, f'token_type="{kind}"', **kwargs)


def ratio(n, d):
    return f"WITH (inputs = {d}) 100 * (({n}) or (0 * inputs)) / (inputs > 0)"


def row(title, y, collapsed=False):
    PANELS.append(
        {
            "id": len(PANELS) + 1,
            "type": "row",
            "title": title,
            "collapsed": collapsed,
            "panels": [],
            "gridPos": {"x": 0, "y": y, "w": 24, "h": 1},
        }
    )


def panel(
    title,
    box,
    expr,
    unit="short",
    description="",
    legend="{{device_name}}",
    color=ORANGE,
    kind="stat",
    decimals=0,
    **options,
):
    x, y, w, h = box
    series = kind == "timeseries"
    targets = []
    for i, (name, q) in enumerate(expr if isinstance(expr, list) else [(legend, expr)]):
        targets.append(
            {
                "refId": chr(65 + i),
                "datasource": DS,
                "expr": SCOPE.replace("@names@", HISTORY if "claude_code_" in q else "  named(v) = v,\n")
                + "\n"
                + q,
                "legendFormat": name,
                "instant": not series,
                "range": series,
                "format": "time_series",
            }
        )
    fields = {
        "unit": "locale" if unit == "short" and not series else unit,
        "decimals": decimals,
        "noValue": "No samples",
        "color": {"mode": "fixed", "fixedColor": color} if color else {"mode": "palette-classic"},
    }
    opts = {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}}
    if kind == "stat":
        opts.update(
            graphMode="none",
            colorMode="value",
            justifyMode="center",
            textMode="value",
            text={"valueSize": 32},
            orientation="horizontal",
        )
    elif kind == "bargauge":
        fields.update(displayName="${__field.displayName}")
        opts.update(
            orientation="horizontal",
            displayMode="basic",
            showUnfilled=True,
            namePlacement="left",
            valueMode="color",
            text={"titleSize": 14, "valueSize": 18},
        )
        fields["min"] = 0
    elif series:
        fields.update(
            min=0,
            custom={
                "drawStyle": "bars",
                "barAlignment": -1,
                "lineWidth": 0,
                "fillOpacity": 85,
                "stacking": {"mode": "normal", "group": "A"},
            },
        )
        opts = {
            "legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
            "tooltip": {"mode": "multi", "sort": "desc"},
        }
    opts.update(options)
    p = {
        "id": len(PANELS) + 1,
        "title": title,
        "type": kind,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "datasource": DS,
        "description": description,
        "targets": targets,
        "options": opts,
        "fieldConfig": {"defaults": fields, "overrides": []},
    }
    if series:
        p.update(maxDataPoints=96, interval="1h")
    PANELS.append(p)
    return p


def coverage(metric, name, y):
    # Synthetic roster only for missing telemetry, never as a zero in usage panels.
    roster = " or ".join(
        f'label_set(vector(-1),"device_name","{m}","device_class","{g}")'
        for m, g in MACHINES.items()
        if metric == CLAUDE or m != "unattributed"
    )
    observed = roll(metric, window="14d", model=False, fn="tlast_over_time")
    query = (
        f"sort_by_label((time() - max by(device_name) ({observed})) or on(device_name) "
        f'max by(device_name)(scope({roster})), "device_name")'
    )
    p = panel(
        name + " · last token sample",
        (0, y, 24, 3),
        query,
        "s",
        "Age at range end, across all models. Green ≤ 15 min, amber up to 24 h, red older. "
        "Unknown = no sample in 14 days. A sample is not a heartbeat. Claude may repeat "
        "idle counters. Codex sends usage on turns. Unattributed can contain several devices.",
        color=None,
        textMode="value_and_name",
        orientation="vertical",
        wideLayout=False,
        text={"titleSize": 14, "valueSize": 24},
    )
    p["fieldConfig"]["defaults"].update(
        color={"mode": "thresholds"},
        thresholds={
            "mode": "absolute",
            "steps": [
                {"value": None, "color": "green"},
                {"value": 900, "color": "orange"},
                {"value": 86400, "color": "red"},
            ],
        },
        mappings=[
            {"type": "value", "options": {"-1": {"text": "Unknown", "color": "text", "index": 0}}}
        ],
    )


def bar(title, box, q, legend, description, unit="short", color=None, decimals=0):
    panel(title, box, q, unit, description, legend, color, "bargauge", decimals)


def overview():
    row("Coverage  /  all models", 0)
    coverage(CLAUDE, "Claude Code", 1)
    coverage(CODEX, "Codex", 4)
    row("Selected range  /  Claude Code and Codex", 7)
    c_in = total(CLAUDE, 'type=~"input|cacheCreation|cacheRead"')
    c_out = total(CLAUDE, 'type="output"')
    c_read = total(CLAUDE, 'type="cacheRead"')
    sessions = "count((" + total(CLAUDE, 'session_id!=""', by="session_id") + ") > 0)"
    sessions += " or (0 * " + total(CLAUDE, 'session_id!=""') + ")"
    for name, y, color, values in [
        ("Claude", 8, ORANGE, [total(CLAUDE), c_in, c_out, ratio(c_read, c_in), sessions]),
        (
            "Codex",
            12,
            BLUE,
            [
                codex(),
                codex("input"),
                codex("output"),
                ratio(codex("cached_input"), codex("input")),
                total(TURNS),
            ],
        ),
    ]:
        for i, (label, q) in enumerate(
            zip(["total tokens", "input", "output", "cache", "sessions" if y == 8 else "turns"], values)
        ):
            note = (
                "Claude input = regular + cache writes + cache reads. Includes all query sources. "
                "Cache is the share of input read from cache. Absent reads with observed input count as zero. Active sessions count distinct IDs with positive token deltas, across models."
                if y == 8
                else "Turns with usage. Absent reads with observed input count as zero. Cached tokens are part of input and reasoning is part "
                "of output. Turns can contain multiple requests. No session IDs in metrics."
            )
            panel(
                name + " · " + label,
                (i * 5 if i < 4 else 19, y, 5 if i != 3 else 4, 4),
                q,
                "percent" if i == 3 else "short",
                note,
                color=color,
                decimals=2 if i == 3 else 0,
                text={"valueSize": 28},
            )


def breakdown():
    row("Attribution  /  machine and model totals", 21)
    for i, (name, metric, color) in enumerate([("Claude", CLAUDE, ORANGE), ("Codex", CODEX, BLUE)]):
        for y, field, label, h in [
            (22, "device_class", "work and personal", 5),
            (27, "device_name", "machines", 6),
            (33, "model", "models", 7),
        ]:
            q = total(metric, 'token_type="total"' if metric == CODEX else "", by=field)
            bar(
                name + " · tokens by " + label,
                (12 * i, y, 12, h),
                f"sort_desc({q})",
                "{{" + field + "}}",
                "Totals by " + field + ". Untagged sources remain in the unattributed group. "
                "Models are client-reported. Different tokenizers make cross-tool comparisons approximate.",
                color=color,
            )
    row("Trends  /  non-overlapping buckets", 40)
    for i, (name, q) in enumerate(
        [
            ("Claude", total(CLAUDE, by="model", window="$__interval")),
            ("Codex", codex(by="model", window="$__interval")),
        ]
    ):
        panel(
            name + " · tokens by model · per bucket",
            (12 * i, 41, 12, 8),
            q,
            description="Bucket ending at each timestamp. At least one hour. Edges align to the step "
            "and may extend beyond the range or omit the current partial bucket. Use the stats for totals.",
            legend="{{model}}",
            kind="timeseries",
            color=None,
        )
    for i, (title, q, unit, legend) in enumerate(
        [
            (
                "Tokens · daily",
                [
                    ("Claude Code", total(CLAUDE, window="$__interval")),
                    ("Codex", codex(window="$__interval")),
                ],
                "short",
                "",
            ),
            (
                "Claude · reported API equivalent by model · daily",
                total(COST, by="model", window="$__interval"),
                "currencyUSD",
                "{{model}}",
            ),
        ]
    ):
        p = panel(
            title,
            (12 * i, 49, 12, 8),
            q,
            unit,
            "UTC days ending at the timestamp. Choose 7d or 30d for "
            "daily history. Excludes the current partial day. At long ranges the step grows to $__interval.",
            legend=legend,
            kind="timeseries",
            color=None,
            decimals=2 if i else 0,
        )
        p.update(interval="1d", maxDataPoints=366)
        if not i:
            p["fieldConfig"]["defaults"]["custom"].update(
                drawStyle="line",
                lineWidth=2,
                fillOpacity=8,
                showPoints="always",
                stacking={"mode": "none", "group": "A"},
            )
            p["fieldConfig"]["overrides"] = [
                {
                    "matcher": {"id": "byName", "options": name},
                    "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": color}}],
                }
                for name, color in [("Claude Code", ORANGE), ("Codex", BLUE)]
            ]


# Standard USD per million tokens. Cache lifetime isn't present on the counters.
# Models with prompt-size tiers (notably Haiku 5.5) require per-request context.
# https://platform.claude.com/docs/en/about-claude/pricing · checked 2026-12-14
#                        input  output  read  write 5m   write 1h
PRICES = {
    "claude-fable-5-2": (8, 40, 0.2, 10, 16),
    "claude-fable-5-1": (10, 50, 0.25, 12.5, 20),
    "claude-fable-5": (10, 50, 1, 12.5, 20),
    "claude-opus-5-5": (4, 20, 0.2, 5, 8),
    "claude-opus-5": (5, 25, 0.5, 6.25, 10),
    "claude-opus-4-8": (5, 25, 0.5, 6.25, 10),
    "claude-sonnet-5-5": (2, 10, 0.1, 2.5, 4),
    "claude-sonnet-5": (2, 10, 0.2, 2.5, 4),
    "claude-sonnet-4-6": (3, 15, 0.3, 3.75, 6),
    "claude-haiku-4-5-20251001": (1, 5, 0.1, 1.25, 2),
}


def priced(hour=False, missing=False, by=""):
    # Vector join on observed model and token type. Strip the context suffix for
    # price lookup only. The original model identity stays in the output.
    keys = []
    for model, (inp, out, read, short, long) in PRICES.items():
        for key, rate in zip(
            ["input", "output", "cacheRead", "cacheCreation"], [inp, out, read, long if hour else short]
        ):
            keys.extend([f'"{model}/{key}"', f'"{rate}"'])
    v = total(CLAUDE, by="model,type")
    prices = (
        'label_value(label_map(label_join(label_replace(vol,"base","$1","model",'
        '"^(.+?)(?:[[]1m[]])?$"),"price","/","base","type"),"price",' + ",".join(keys) + '),"price")'
    )
    amount = "vol unless on(model,type) rates" if missing else "vol * on(model,type) rates / 1e6"
    return f"WITH (vol = {v}, rates = {prices}) sum" + (f" by ({by})" if by else "") + f" ({amount})"


def cost_summary():
    row("Claude Code  /  API-equivalent estimates in USD", 16)
    note = (
        "Repriced at standard 2026-12-14 rates, even for older activity. Priced models only. Assumes standard speed, "
        "no geography surcharge and the indicated lifetime for every cache write. [1m] uses base "
        "model prices. Missing models and tier-dependent rates are excluded. No billing data."
    )
    for i, (title, q) in enumerate(
        [
            ("Reported estimate", total(COST)),
            ("Priced · 5m writes", priced()),
            ("Priced · 1h writes", priced(True)),
        ]
    ):
        panel(
            title,
            (6 * i, 17, 6, 4),
            q,
            "currencyUSD",
            "Claude’s own cost counter. May include models outside the price table." if i == 0 else note,
            decimals=2,
        )
    # A zero needs evidence of consumption telemetry. Do not mask a missing feed.
    panel(
        "Unpriced tokens",
        (18, 17, 6, 4),
        priced(missing=True) + " or (0 * " + total(CLAUDE) + ")",
        description=note,
        color="#E0B400",
    )
    return note


def costs(note):
    row("Claude Code  /  cost by machine and model", 57)
    for i, (title, q, legend) in enumerate(
        [
            ("Reported by machine", total(COST, by="device_name"), "{{device_name}}"),
            ("Reported by model", total(COST, by="model"), "{{model}}"),
            ("Unpriced · model", priced(missing=True, by="model"), "{{model}}"),
        ]
    ):
        bar(
            title,
            (8 * i, 58, 8, 5),
            f"sort_desc({q})",
            legend,
            note if i == 2 else "Exporter estimate by " + legend,
            "short" if i == 2 else "currencyUSD",
            decimals=0 if i == 2 else 2,
        )
    for i, hour in enumerate([False, True]):
        bar(
            "Priced by model · " + ("1h" if hour else "5m") + " writes",
            (12 * i, 63, 12, 6),
            f"sort_desc({priced(hour, by='model')})",
            "{{model}}",
            note,
            "currencyUSD",
            decimals=2,
        )


def details():
    row("Tool detail  /  starts, session time and edit decisions span all models", 69)
    bar(
        "Claude · token categories",
        (0, 70, 8, 6),
        total(CLAUDE, by="type"),
        "{{type}}",
        "Mutually exclusive token categories from the Claude client.",
    )
    bar(
        "Claude · sources",
        (8, 70, 8, 6),
        total(CLAUDE, by="query_source"),
        "{{query_source}}",
        "Main, auxiliary and subagent activity are included once in the total. Older data can lack source.",
    )
    bar(
        "Codex · input and output subsets",
        (16, 70, 8, 6),
        total(CODEX, 'token_type=~"cached_input|cache_write_input|reasoning_output"', by="token_type"),
        "{{token_type}}",
        "These are subsets. Do not add them to input, output or total.",
        color=BLUE,
    )
    no_model = (
        "All models for the selected machines and class. This series lacks a reliable model label."
    )
    bar(
        "Claude · starts by type",
        (0, 76, 6, 5),
        total("claude_code_session_count_total", by="start_type", model=False),
        "{{start_type}}",
        no_model + " Includes non-interactive launches and resumes. agents_view opens the local UI.",
    )
    bar(
        "Claude · session time",
        (6, 76, 6, 5),
        total("claude_code_active_time_seconds_total", by="type", model=False),
        "{{type}}",
        no_model + " Cumulative session-seconds can overlap and exceed elapsed time.",
        unit="s",
    )
    bar(
        "Claude · lines changed",
        (12, 76, 6, 5),
        total("claude_code_lines_of_code_count_total", by="type"),
        "{{type}}",
        "Gross lines added or removed, including repeated edits.",
    )
    bar(
        "Claude · edit decisions",
        (18, 76, 6, 5),
        total("claude_code_code_edit_tool_decision_total", by="decision", model=False),
        "{{decision}}",
        no_model + " Edit decisions only. General tool events require a separate source.",
    )
    panel(
        "Codex · HTTP attempts",
        (0, 81, 8, 4),
        total(REQUESTS),
        description="Native codex.api_request "
        "observations can include retries. WebSocket traffic can differ. Distinct from turns.",
        color=BLUE,
    )
    panel(
        "Codex · unpriced tokens",
        (8, 81, 8, 4),
        codex(),
        description="Native metrics do not supply USD. "
        "No price or subscription assumptions are applied.",
        color=BLUE,
    )
    PANELS.append(
        {
            "id": len(PANELS) + 1,
            "title": "Measurement limits",
            "type": "text",
            "gridPos": {"x": 16, "y": 81, "w": 8, "h": 4},
            "options": {
                "mode": "markdown",
                "content": "Codex reports turns and HTTP attempts. Session IDs and USD are unavailable. Claude lacks a "
                "request counter. **No samples** means coverage is unknown.",
            },
        }
    )
    row("Diagnostics  /  Claude counter resets and first samples", 85, True)
    start = len(PANELS)
    for i, (label, m) in enumerate([("Token", CLAUDE), ("Cost", COST)]):
        panel(
            label + " counter resets",
            (i * 6, 86, 6, 4),
            total(m, fn="resets"),
            description="Observed decreases before aggregation. Exporter restarts may reset a series.",
        )
    panel(
        "Tokens added by zero-start assumption",
        (12, 86, 12, 4),
        total(CLAUDE) + " - " + total(CLAUDE, fn="increase"),
        description="increase_pure minus increase. Large first samples can represent work before the "
        "first flush. A delayed first observation of a running counter can overstate usage.",
    )
    last_change = roll(CLAUDE, window="24h", model=False, fn="tlast_change_over_time")
    bar(
        "Claude · last token counter change (24h)",
        (0, 90, 12, 6),
        "time() - max by(device_name) (" + last_change + ")",
        "{{device_name}}",
        "Across all models. Repeated exports do not count. Resets can count as changes. "
        "A series with only one observation may not have a change.",
        "s",
    )
    bar(
        "Claude · last sample by installation (14d)",
        (12, 90, 12, 6),
        "time() - max by(os_type,installation) (label_replace("
        + roll(CLAUDE, window="14d", model=False, fn="tlast_over_time")
        + ', "installation", "$1", "user_id", "^(.{6}).*$"))',
        "{{os_type}} · {{installation}}",
        "Age of last token sample by OS and shortened installation ID. A reinstall can change "
        "the ID. A fresh sample is not evidence of token consumption. All models.",
        "s",
    )
    PANELS[start - 1]["panels"] = PANELS[start:]
    del PANELS[start:]


def variables():
    ds = {
        "name": "datasource",
        "type": "constant",
        "query": "vm-claude",
        "hide": 2,
        "skipUrlSync": True,
        "current": {"text": "VictoriaMetrics Claude Code", "value": "vm-claude", "selected": True},
    }

    def custom(name, label, choices):
        return {
            "name": name,
            "label": label,
            "type": "custom",
            "query": ",".join(choices),
            "multi": True,
            "includeAll": True,
            "allValue": ".*",
            "current": {"text": ["All"], "value": ["$__all"]},
            "options": [{"text": "All", "value": "$__all", "selected": True}]
            + [{"text": k, "value": k, "selected": False} for k in choices],
        }

    models = (
        'query_result(count by(model)(last_over_time({__name__=~"'
        + CLAUDE
        + "|"
        + CODEX
        + '",model!=""}[$__range])))'
    )
    model = {
        "name": "model",
        "label": "Model",
        "type": "query",
        "query": models,
        "definition": models,
        "regex": '/model="([^"]+)"/',
        "multi": True,
        "includeAll": True,
        "allValue": ".*",
        "refresh": 2,
        "sort": 1,
        "datasource": DS,
        "current": {"text": ["All"], "value": ["$__all"]},
    }
    return [
        ds,
        custom("machine", "Machine", MACHINES),
        custom("group", "Class", ["personal", "work", "unattributed"]),
        model,
    ]


def render():
    PANELS.clear()
    overview()
    note = cost_summary()
    breakdown()
    costs(note)
    details()
    dashboard = {
        "uid": "claude-code-unified-v4",
        "title": "Claude Code + Codex — Unified v4",
        "description": "Usage observed by the dedicated vm-claude store. Filter by machine and class. "
        "Model applies to model-bearing usage only. No samples is not zero.",
        "tags": ["claude-code", "codex", "applications", "v4"],
        "editable": True,
        "graphTooltip": 1,
        "schemaVersion": 42,
        "version": 1,
        "timezone": "utc",
        "time": {"from": "now-24h", "to": "now"},
        "refresh": "5m",
        "templating": {"list": variables()},
        "panels": PANELS,
        "links": [
            {
                "title": "Claude pricing",
                "type": "link",
                "url": "https://platform.claude.com/docs/en/about-claude/pricing",
                "targetBlank": True,
            }
        ],
    }
    return (
        """# Generated by tools/claudecode_v4.py
apiVersion: v1
kind: ConfigMap
metadata:
  name: grafana-dashboard-claude-code-unified-v4
  namespace: monitoring
  labels:
    grafana_dashboard: "1"
  annotations:
    grafana_folder: "Applications"
data:
  claudecode-unified-v4.json: |-
"""
        + indent(json.dumps(dashboard, indent=2, ensure_ascii=False), "    ")
        + "\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    content = render()
    if args.check:
        if OUT.read_text() != content:
            raise SystemExit("Out of date: " + str(OUT))
    else:
        OUT.write_text(content)
