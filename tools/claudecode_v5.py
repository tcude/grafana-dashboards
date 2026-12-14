"""Generate Unified v5. Reuse v4's counter, device attribution and panel helpers."""

import argparse
import json
import re
from textwrap import indent

import claudecode_v4 as v4
from claudecode_v4 import (
    BLUE,
    CLAUDE,
    CODEX,
    COST,
    ORANGE,
    PANELS,
    codex,
    panel,
    ratio,
    total,
)

OUT = v4.OUT.with_name("claudecode-unified-v5.yaml")
PURPLE, GREEN, GOLD, GRAY = "#B799FF", "#73BF69", "#F2CC60", "#9BA6B8"
USD = "currencyUSD"
# Standard short context USD per million, 2026-12-14. Input, output, read, 30m write.
# https://developers.openai.com/api/docs/pricing
# https://developers.openai.com/api/docs/models/gpt-6.2-astra
RATES = {
    "gpt-6.3-astra": (8, 40, 0.4, 10),
    "gpt-6.2-astra": (8, 40, 0.4, 10),
    "gpt-6.2-sol": (2, 10, 0.1, 2.5),
    "gpt-6.1-terra": (1, 5, 0.05, 1.25),
    "gpt-6-luna": (0.1, 0.5, 0.01, 0.125),
}
TOOLS = [("Claude", ORANGE, total(CLAUDE)), ("Codex", BLUE, codex())]
C_NOTE = "Claude Code’s API cost counter includes models outside the independent price check, including Haiku 5.5 when reported. No billing data."
X_NOTE = (
    "Standard short-context rates on supported models, with 30-minute cache writes. "
    "Reads and writes replace ordinary input. Reasoning is already in output. "
    "Long contexts, retention, speed tiers and discounts can change the price. No billing data."
)
FEE_NOTE = (
    "The full plan fee scales with the selected duration using a 30-day month, even when usage is filtered or telemetry started late. "
    "The difference can be negative. Partial coverage understates observed API value."
)
UNKNOWN = (
    "Unknown machine includes untagged observations without a unique installation match in the last 14 days at range end. "
    "Those tokens still count toward All."
)
C_INPUT = total(CLAUDE, 'type=~"input|cacheRead|cacheCreation"')
SHARE = [ratio(total(CLAUDE, 'type="cacheRead"'), C_INPUT), ratio(codex("cached_input"), codex("input"))]
BOTH = f"WITH (c = {total(CLAUDE)}, x = {codex()}) ((c + x) or c or x)"


# Use a numeric label for user-supplied values so a blank or nonnumeric input yields no data.
def number(var):
    return 'scalar(label_value(label_set(vector(1),"n","${' + var + '}"),"n"))'


def fee(tool):
    return f"({number(tool.lower() + '_fee')} * $__range_s / 2592000)"


def codex_price(by="", missing=False, cache=False):
    # Join after grouping the additive batches. Never price a total-only model as zero.
    vol = total(CODEX, by="model,token_type,device_name")
    pairs = []
    for model, (inp, out, read, write) in RATES.items():
        costs = (0, 0, inp - read, inp - write) if cache else (inp, out, read - inp, write - inp)
        for typ, price in zip(["input", "output", "cached_input", "cache_write_input"], costs):
            pairs.extend([model + "/" + typ, str(round(price, 6))])
    table = ",".join(json.dumps(s) for s in pairs)
    keys = "model,device_name"
    calc = f"""WITH (
      vol = {vol},
      rates = label_value(label_map(label_join(vol,"key","/","model","token_type"),"key",{table}),"key"),
      costs = vol * on({keys},token_type) rates / 1e6,
      complete = label_match(costs,"token_type","input") and on({keys}) label_match(costs,"token_type","output")
    ) """
    expr = (
        f'label_match(vol,"token_type","total") unless on({keys}) complete'
        if missing
        else f"costs and on({keys}) complete"
    )
    return calc + ("sum by (" + by + ")" if by else "sum") + " (" + expr + ")"


def claude_cache():
    # Cost of replacing reads/writes with ordinary input, net of the 5m write premium.
    table = []
    for model, (inp, _, read, write, _) in v4.PRICES.items():
        table.extend(
            [
                model + "/cacheRead",
                str(round(inp - read, 6)),
                model + "/cacheCreation",
                str(round(inp - write, 6)),
            ]
        )
    return (
        "WITH (v = "
        + total(CLAUDE, by="model,type")
        + ', r = label_value(label_map(label_join(label_replace(v,"base","$1","model","^(.+?)(?:[[]1m[]])?$"),"key","/","base","type"),"key",'
        + ",".join(json.dumps(s) for s in table)
        + '),"key")) sum(v * on(model,type) r / 1e6)'
    )


def override(p, key, color=None, label=None, **props):
    if color:
        props["color"] = {"mode": "fixed", "fixedColor": color}
    if label:
        props["displayName"] = label
    p["fieldConfig"]["overrides"].append(
        {
            "matcher": {"id": "byName", "options": key},
            "properties": [{"id": k, "value": v} for k, v in props.items()],
        }
    )


def friendly(p, tool):
    # Preserve the original model in the data and filter.
    models = (
        list(v4.PRICES) + ["claude-haiku-5-5", "claude-opus-5-5[1m]"]
        if tool == "Claude"
        else list(RATES)
    )
    shades = (
        [
            "#FFCB72",
            "#F5A667",
            "#DD6B38",
            "#FF9830",
            "#F47660",
            "#C87F47",
            "#FFC6A2",
            "#D59269",
            "#FFAD33",
            "#FFDB88",
            "#FAC858",
            "#EF7855",
        ]
        if tool == "Claude"
        else ["#70CFFF", "#8FADFF", BLUE, "#3581B8", "#91E0EA"]
    )
    for key, color in zip(models, shades):
        if tool == "Claude":
            family, *version = key.removesuffix("-20251001").split("-")[1:]
            label = family.title() + " " + ".".join(version).replace("[", " [")
        else:
            _, version, family = key.split("-")
            label = "GPT " + version + " " + family.title()
        override(p, key, color, label)


def stat(title, box, q, color, note, unit="short", dec=2):
    p = panel(
        title,
        box,
        q,
        unit,
        note,
        color=color,
        decimals=dec,
        text={"valueSize": 44 if box[2] >= 6 else (32 if box[2] >= 4 else 27)},
    )
    p["fieldConfig"]["defaults"]["unit"] = unit
    return p


def bar(title, box, q, key, tool, note, unit="short"):
    p = panel(
        title,
        box,
        f"sort_desc({q})",
        unit,
        note,
        "{{" + key + "}}",
        ORANGE if tool == "Claude" else BLUE,
        "bargauge",
        2,
    )
    p["fieldConfig"]["defaults"]["unit"] = unit
    if key == "model" and "writes by model" not in title and "outside" not in title:
        friendly(p, tool)
    if key.startswith("device"):
        override(p, "unattributed", GRAY, "Unknown machine")
    return p


def overview():
    v4.row("Usage   /   selected range", 0)
    stat(
        "All observed tokens",
        (0, 1, 6, 5),
        BOTH,
        PURPLE,
        "Sums the available tools. Tokenizers differ. Check coverage below for silent machines.",
    )
    for i, (name, color, tokens) in enumerate(TOOLS):
        stat(
            name + " · total tokens",
            (6 + i * 6, 1, 6, 5),
            tokens,
            color,
            "Input plus output, including cache traffic once.",
        )
        x = 12 * i
        session = (
            "count(("
            + total(CLAUDE, 'session_id!=""', by="session_id")
            + ") > 0) or (0 * "
            + total(CLAUDE, 'session_id!=""')
            + ")"
        )
        values = [
            ("input", codex("input") if i else C_INPUT),
            ("output", codex("output") if i else total(CLAUDE, 'type="output"')),
            ("cache", SHARE[i]),
            ("turns" if i else "sessions", total(v4.TURNS) if i else session),
        ]
        for j, (label, q) in enumerate(values):
            note = (
                "Cached input and reasoning output are subsets. Turns with usage can include multiple requests."
                if i
                else "Input includes regular input, reads and writes. Sessions count distinct IDs with positive token usage."
            )
            p = stat(
                (name + " · " + label if j != 3 else ("Codex turns" if i else "Sessions")),
                (x + j * 3, 6, 3, 4),
                q,
                color,
                note + " Cache hit % measures input tokens read from cache.",
                "percent" if j == 2 else "short",
                [2, 2, 1, 0][j],
            )
            if j == 3:
                p["fieldConfig"]["defaults"]["unit"] = "locale"
    stat(
        "Water · illustrative US gal",
        (18, 1, 6, 5),
        f"({BOTH}) * {number('water')} / 1000 * 0.000264172",
        "#56C7CF",
        "Illustration only. Uses the v2 assumption of 1 mL per 1,000 observed tokens by default, including cache reads. No provider water or energy measurement is available.",
        "suffix: gal",
        1,
    )


def variables():
    vs = v4.variables()
    for v in vs[1:3]:
        v["query"] = v["query"].replace("unattributed", "Unknown machine : unattributed")
        v["options"][-1]["text"] = "Unknown machine"
    for name, label, val in [
        ("claude_fee", "Claude $/mo", "100"),
        ("codex_fee", "Codex $/mo", "100"),
        ("water", "mL / 1k tokens", "1"),
    ]:
        vs.append(
            {
                "name": name,
                "label": label,
                "type": "textbox",
                "query": val,
                "current": {"text": val, "value": val},
            }
        )
    # Grafana floors range timestamps to a step boundary. Shift the lookback forward
    # to the chosen end so the newest sparse batch is in the last plotted bucket.
    for name, value in [
        ("bucket", "(60 + ($__range_s > bool 7200) * 3540 + ($__range_s > bool 172800) * 82800)"),
        ("phase", "${__to:date:seconds} % ${bucket}"),
    ]:
        q = 'query_result(count_values("seconds",vector(' + value + ")))"
        vs.append(
            {
                "name": name,
                "type": "query",
                "query": q,
                "definition": q,
                "hide": 2,
                "skipUrlSync": True,
                "datasource": v4.DS,
                "refresh": 2,
                "regex": '/seconds="([0-9]+)"/',
            }
        )
    return vs


def trend(title, box, series, note, unit="short", model=None, lines=False):
    targets = []
    for legend, q, color in series:
        expr = q.replace("[$__range]", "[${bucket}s] offset -${phase}s")
        if legend != "Plan fee":
            # Lower the cardinality of the historical installation join after
            # per-series deltas. Retain the labels used by this trend.
            if "claude_code_" in expr:
                keep = "user_id,device_name" + (",model" if model else "")
                expr = re.sub(r"scope\((increase_pure\([^)]+\))\)", rf"scope(sum by({keep})(\1))", expr)
            expr = f"(({expr}) and on() (time() + ${{phase}} > ${{__from:date:seconds}}))"
            if legend == "API value":
                expr = f"keep_last_value(running_sum({expr}))"
        targets.append((legend, expr))
    p = panel(
        title,
        box,
        targets,
        unit,
        note
        + " Buckets end at the selected UTC clock offset from each tick. Daily over 48h, hourly over 2h, otherwise per minute. The earliest bucket may extend before the start. Use cards for exact range totals.",
        color=series[0][2],
        kind="timeseries",
        decimals=2,
    )
    p.update(interval="${bucket}s", maxDataPoints=1500)
    for t in p["targets"]:
        t["interval"] = "${bucket}s"
        t["expr"] = t["expr"].replace("@ end()", "@ ${__to:date:seconds}")
    custom = p["fieldConfig"]["defaults"]["custom"]
    custom.update(barAlignment=0)
    if lines:
        custom.update(
            drawStyle="line",
            lineWidth=2,
            fillOpacity=9,
            showPoints="always",
            pointSize=5,
            stacking={"mode": "none", "group": "A"},
        )
    if model:
        friendly(p, model)
    else:
        for name, q, color in series:
            if name == "Plan fee":
                override(
                    p,
                    name,
                    color,
                    **{
                        "custom.lineStyle": {"fill": "dash", "dash": [7, 5]},
                        "custom.fillOpacity": 0,
                        "custom.showPoints": "never",
                    },
                )
            else:
                override(p, name, color)
    return p


def economics():
    v4.row(
        "API value   /   observed usage vs. prorated plans • 30-day months • gaps reduce estimated savings",
        10,
    )
    for i, (name, color, _) in enumerate(TOOLS):
        q = codex_price() if i else total(COST)
        note = (X_NOTE if i else C_NOTE) + " " + FEE_NOTE
        plan = fee(name)
        x = i * 12
        stat(
            name + (" · API model estimate" if i else " · reported API value"),
            (x, 11, 5, 5),
            q,
            color,
            note,
            USD,
            4 if i else 2,
        )
        diff = stat(name + " · est. savings", (x + 5, 11, 4, 5), f"({q}) - {plan}", GREEN, note, USD)
        diff["fieldConfig"]["defaults"].update(
            color={"mode": "thresholds"},
            thresholds={
                "mode": "absolute",
                "steps": [{"value": None, "color": GOLD}, {"value": 0, "color": GREEN}],
            },
        )
        stat(
            name + " / plan",
            (x + 9, 11, 3, 5),
            f"({q}) / ({plan} > 0)",
            GREEN,
            note,
            "suffix:×",
            4 if i else 2,
        )
        trend(
            name + " · cumulative API value vs. plan",
            (x, 16, 12, 7),
            [("API value", q, color), ("Plan fee", f"vector({plan})", GREEN)],
            note,
            USD,
            lines=True,
        )
        stat(
            name + " · $/day",
            (x, 23, 3, 4),
            f"({q}) * 86400 / $__range_s",
            color,
            "Average over the full selection. " + note,
            USD,
            4 if i else 2,
        )
        stat(name + " · plan", (x + 3, 23, 3, 4), f"vector({plan})", GREEN, FEE_NOTE, USD)
        stat(
            name + " · cache Δ",
            (x + 6, 23, 3, 4),
            codex_price(cache=True) if i else claude_cache(),
            color,
            "Estimated API cost avoided compared to paying standard input for all reads and writes. Net of write premium, supported models only. Already reflected in API value. Assumes "
            + ("30m writes." if i else "5m writes."),
            USD,
            4 if i else 2,
        )

        first = v4.roll(CODEX if i else CLAUDE, 'token_type="total"' if i else "", fn="tfirst_over_time")
        p = stat(
            name + " since",
            (x + 9, 23, 3, 4),
            f"min({first}) * 1000",
            color,
            "First token sample in this selection, UTC. Late starts or gaps can make savings look low.",
            "time:MMM D HH:mm",
        )
        p["options"]["text"] = {"valueSize": 21}


def attribution():
    v4.row("Attribution   /   where the work happened", 27)
    for i, (name, color, _) in enumerate(TOOLS):
        x = 12 * i
        for key, label, box in [
            ("device_class", "work vs. personal", (x, 28, 6, 7)),
            ("device_name", "tokens by machine", (x + 6, 28, 6, 7)),
            ("model", "tokens by model", (x, 35, 12, 8)),
        ]:
            q = codex(by=key) if i else total(CLAUDE, by=key)
            p = bar(
                name + " · " + label,
                box,
                q,
                key,
                name,
                UNKNOWN if key != "model" else "Client-reported model. Context suffixes stay separate.",
            )
            if key == "device_class":
                p["type"] = "piechart"
                p["options"] = {
                    "pieType": "donut",
                    "reduceOptions": p["options"]["reduceOptions"],
                    "displayLabels": [],
                    "legend": {
                        "showLegend": True,
                        "displayMode": "table",
                        "placement": "bottom",
                        "values": ["value", "percent"],
                        "height": 110,
                    },
                    "tooltip": {"mode": "single"},
                }
                override(p, "work", color, "Work")
                override(p, "personal", "#96D8FF" if i else "#FFD18E", "Personal")
    v4.row("Trends   /   daily • hourly up to 48h • per minute up to 2h", 43)
    for i, (name, color, q) in enumerate(TOOLS):
        trend(
            name + " · model volume",
            (12 * i, 44, 12, 8),
            [("{{model}}", codex(by="model") if i else total(CLAUDE, by="model"), color)],
            "Model volume, including cached input once.",
            model=name,
        )
        trend(
            name + " · API value",
            (12 * i, 52, 12, 7),
            [(name, codex_price() if i else total(COST), color)],
            X_NOTE if i else C_NOTE,
            USD,
        )
    trend(
        "Token volume",
        (0, 59, 12, 7),
        [(n, q, c) for n, c, q in TOOLS],
        "Different tokenizers make cross-tool comparisons approximate.",
        lines=True,
    )
    trend(
        "Cache reads as a share of input",
        (12, 59, 12, 7),
        [(n, SHARE[i], c) for i, (n, c, _) in enumerate(TOOLS)],
        "No percentage without measured positive input.",
        "percent",
        lines=True,
    )


def diagnostics():
    v4.row("API value   /   machine and model breakdown", 66)
    for i, (name, color, _) in enumerate(TOOLS):
        for key, y, h in [("device_name", 67, 6), ("model", 73, 8)]:
            p = bar(
                name + " · USD by " + ("machine" if y == 67 else "model"),
                (12 * i, y, 12, h),
                codex_price(by=key) if i else total(COST, by=key),
                key,
                name,
                X_NOTE if i else C_NOTE,
                USD,
            )
            if i:
                p["fieldConfig"]["defaults"]["decimals"] = 4
    v4.row(
        "Telemetry   /   age of last sample across all models • unknown means no sample in 14 days", 81
    )
    for i, (name, metric) in enumerate([("Claude", CLAUDE), ("Codex", CODEX)]):
        v4.coverage(metric, name, 82 + i * 3)
        override(PANELS[-1], "unattributed", label="Unknown machine")
    v4.row("Token detail   /   categories and sources", 88)
    start = len(PANELS)
    v4.details()
    details = {p["title"]: p for p in PANELS[start:]}
    counters = PANELS[-1]["panels"]
    del PANELS[start:]

    def detail(name, x, y, w, h):
        p = details[name]
        p["gridPos"] = {"x": x, "y": y, "w": w, "h": h}
        fields = p["fieldConfig"]["defaults"]
        if name.startswith("Claude"):
            fields["color"] = {"mode": "fixed", "fixedColor": ORANGE}
        if fields["unit"] == "locale" and y == 89:
            fields.update(unit="short", decimals=2)
        PANELS.append(p)
        return p

    for j, label in enumerate(
        ["Claude · token categories", "Claude · sources", "Codex · input and output subsets"]
    ):
        p = detail(label, 8 * j, 89, 8, 6)
        for key, title in [
            ("cacheCreation", "Cache writes"),
            ("cacheRead", "Cache reads"),
            ("cached_input", "Cached input"),
            ("cache_write_input", "Cache writes"),
            ("reasoning_output", "Reasoning"),
        ]:
            if (j == 0 and "_" not in key) or (j == 2 and "_" in key):
                override(p, key, label=title)
    v4.row("Claude activity   /   starts, time and edit decisions span all models", 95)
    for j, label in enumerate(["starts by type", "session time", "lines changed", "edit decisions"]):
        detail("Claude · " + label, 6 * j, 96, 6, 5)
    v4.row("Price coverage   /   Claude list check is separate from reported API value", 101, True)
    start = len(PANELS)
    note = (
        "Independent Claude price check for supported models only. Haiku 5.5 needs request-level context. "
        + C_NOTE
    )
    for i, hour in enumerate([False, True]):
        stat(
            "Claude · " + ("1h" if hour else "5m") + " writes",
            (i * 6, 102, 6, 4),
            v4.priced(hour),
            ORANGE,
            note,
            USD,
        )
        bar(
            "Claude · " + ("1h" if hour else "5m") + " writes by model",
            (i * 12, 112, 12, 8),
            v4.priced(hour, by="model"),
            "model",
            "Claude",
            note,
            USD,
        )
        p = bar(
            "Claude · list USD by category · " + ("1h" if hour else "5m") + " writes",
            (i * 12, 120, 12, 6),
            v4.priced(hour, by="type"),
            "type",
            "Claude",
            note,
            USD,
        )
        override(p, "cacheCreation", label="Cache writes")
        override(p, "cacheRead", label="Cache reads")
        override(p, "input", label="Regular input")
        override(p, "output", label="Output")
    for i, (name, _, tokens) in enumerate(TOOLS):

        def excluded(by="", codex_tool=i):
            return codex_price(by, missing=True) if codex_tool else v4.priced(missing=True, by=by)

        label = name + (" · outside API estimate" if i else " · outside list check")
        info = "Counted in total tokens. " + (X_NOTE if i else note)
        stat(
            label + " · tokens",
            (12 + i * 6, 102, 6, 4),
            excluded() + " or (0 * " + tokens + ")",
            GOLD,
            info,
        )
        p = bar(label + " by model", (i * 12, 106, 12, 6), excluded("model"), "model", name, info)
        p["fieldConfig"]["defaults"]["color"]["fixedColor"] = GOLD
    PANELS[start - 1]["panels"] = sorted(PANELS[start:], key=lambda p: p["gridPos"]["y"])
    del PANELS[start:]
    v4.row("Diagnostics   /   counter resets, installation history and HTTP attempts", 126, True)
    for p in counters:
        p["gridPos"]["y"] += 41
    detail("Codex · HTTP attempts", 0, 137, 12, 4)
    limits = details["Measurement limits"]
    limits["gridPos"] = {"x": 12, "y": 137, "w": 12, "h": 4}
    attempts = PANELS.pop()
    PANELS[-1]["panels"] = counters + [attempts, limits]


def render():
    PANELS.clear()
    overview()
    economics()
    attribution()
    diagnostics()
    # Keep top-level panels in the same order as the grid.
    PANELS.sort(key=lambda p: (p["gridPos"]["y"], p["gridPos"]["x"]))
    flat = [item for p in PANELS for item in [p, *p.get("panels", [])]]
    for i, p in enumerate(flat, 1):
        p["id"] = i
        for target in p.get("targets", []):
            if target["legendFormat"] == "Plan fee" or p["title"].endswith(" · plan"):
                target["expr"] = target["expr"].split("\n)\n", 1)[-1]
            if target["instant"]:
                # VM 1.147 can split a long instant increase_pure window
                # and count a sparse counter's first value twice. This identity
                # aggregation keeps every label and uses the unsplit evaluation.
                target["expr"] = re.sub(
                    r"(increase(?:_pure)?\([^)]+\))", r"max without(__name__) (\1)", target["expr"]
                )

    d = {
        "uid": "claude-code-unified-v5",
        "title": "Claude Code + Codex — Unified v5",
        "description": "Observed usage from vm-claude. Plan comparisons assume 30 days. No samples means unknown coverage.",
        "tags": ["claude-code", "codex", "applications", "v5"],
        "editable": True,
        "graphTooltip": 1,
        "schemaVersion": 42,
        "version": 1,
        "timezone": "utc",
        "time": {"from": "now-30d", "to": "now"},
        "refresh": "5m",
        "templating": {"list": variables()},
        "panels": PANELS,
        "links": [
            {"title": title, "type": "link", "url": url, "targetBlank": True}
            for title, url in [
                ("Claude pricing", "https://platform.claude.com/docs/en/about-claude/pricing"),
                ("Codex pricing", "https://developers.openai.com/api/docs/pricing"),
                ("Compare v4", "/d/claude-code-unified-v4/"),
            ]
        ],
    }
    return (
        """# Generated by tools/claudecode_v5.py
apiVersion: v1
kind: ConfigMap
metadata:
  name: grafana-dashboard-claude-code-unified-v5
  namespace: monitoring
  labels:
    grafana_dashboard: "1"
  annotations:
    grafana_folder: "Applications"
data:
  claudecode-unified-v5.json: |-
"""
        + indent(json.dumps(d, indent=1, separators=(",", ":"), ensure_ascii=False), "    ")
        + "\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    content = render()
    if parser.parse_args().check:
        if OUT.read_text() != content:
            raise SystemExit("Regenerate " + str(OUT))
    else:
        OUT.write_text(content)
