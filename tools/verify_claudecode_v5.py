# /// script
# requires-python = ">=3.10"
# dependencies = ["PyYAML==6.0.3"]
# ///
"""Exercise the generated dashboard with synthetic samples in a disposable local VM."""

import json
import math
import subprocess
import time
from urllib.parse import urlencode
from urllib.request import urlopen

import yaml
from claudecode_v4 import CLAUDE, CODEX, COST, DS, REQUESTS, TURNS
from claudecode_v5 import OUT, render

IMAGE = "victoriametrics/victoria-metrics:v1.147.0"


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def definition():
    assert OUT.read_text() == render()
    config = yaml.safe_load(OUT.read_text())
    (key,) = config["data"]
    dash = json.loads(config["data"][key])
    assert config["metadata"]["labels"]["grafana_dashboard"] == "1"
    for path in OUT.parent.glob("claudecode*.yaml"):
        if path == OUT:
            continue
        other = yaml.safe_load(path.read_text())
        assert other["metadata"]["name"] != config["metadata"]["name"]
        assert key not in other["data"]
        assert all(json.loads(d)["uid"] != dash["uid"] for d in other["data"].values())
    assert len(json.dumps(config, ensure_ascii=False).encode()) < 260000
    ds, *variables = dash["templating"]["list"]
    assert dash["time"]["from"] == "now-30d"
    assert ds["type"] == "constant" and ds["query"] == "vm-claude" and ds["skipUrlSync"]
    targets = {}
    seen, grid = set(), set()
    for panel in dash["panels"] + [child for p in dash["panels"] for child in p.get("panels", [])]:
        assert panel["id"] not in seen
        seen.add(panel["id"])
        g = panel["gridPos"]
        cells = {(g["x"] + x, g["y"] + y) for x in range(g["w"]) for y in range(g["h"])}
        assert cells and not grid.intersection(cells) and all(0 <= x < 24 for x, y in cells)
        grid.update(cells)
        for target in panel.get("targets", []):
            assert panel["datasource"] == target["datasource"] == DS
            assert target["instant"] != target["range"]
            targets[panel["title"], target["refId"]] = target["expr"]
    for var in variables:
        if var["type"] == "query":
            assert var["datasource"] == DS
            targets[var["name"], "A"] = var["query"].removeprefix("query_result(")[:-1]
    return targets


def check(vm, targets):
    now = int(time.time()) - 120
    lines = []

    def emit(metric, labels, values):
        ts = [(now - 60 * i) * 1000 for i in reversed(range(len(values)))]
        lines.append(
            json.dumps({"metric": {"__name__": metric, **labels}, "values": values, "timestamps": ts})
        )

    tags = {"model": "claude-opus-5-5[1m]", "session_id": "one", "device_name": "dev01"}
    for cat, n in [("input", 100), ("output", 40), ("cacheRead", 60), ("cacheCreation", 20)]:
        emit(CLAUDE, dict(tags, type=cat), [n, n])
    emit("claude_code_session_count_total", {"device_name": "dev01", "user_id": "known"}, [1, 1])
    emit(
        CLAUDE, {"user_id": "known", "session_id": "one", "type": "input", "model": "new-model"}, [2, 4]
    )
    for host in ("work01", "dev01"):
        emit("claude_code_session_count_total", {"device_name": host, "user_id": "ambiguous"}, [1, 1])
    emit(
        CLAUDE,
        {"type": "input", "model": "unknown", "session_id": "two", "user_id": "ambiguous"},
        [0, 10],
    )
    emit(CLAUDE, dict(tags, type="input", device_name="work01", session_id="idle"), [0, 0])
    emit(COST, tags, [0.25, 0.5])
    codex = {"model": "gpt-6.2-sol", "device_name": "work-laptop"}
    for cat, n in [
        ("input", 101),
        ("cached_input", 24),
        ("output", 12),
        ("reasoning_output", 3),
        ("total", 113),
    ]:
        emit(CODEX, dict(codex, token_type=cat), [n, n])
    emit(CODEX, dict(codex, token_type="cache_write_input"), [6, 6])
    emit(CODEX, dict(codex, token_type="total", model="other"), [7])
    emit(TURNS, codex, [1, 1])
    emit(REQUESTS, codex, [2, 1])
    # A long-lived sparse series can be split by VM's instant rollup cache.
    lines.append(
        json.dumps(
            {
                "metric": {"__name__": COST, "model": "sparse", "device_name": "dev01"},
                "timestamps": [(now - 3600 * i) * 1000 for i in reversed(range(72))],
                "values": list(range(72)),
            }
        )
    )
    with urlopen(vm + "/api/v1/import", data="\n".join(lines).encode(), timeout=5) as response:
        assert response.status == 204
    with urlopen(vm + "/internal/force_flush", timeout=5):
        pass

    def results(title, ref="A", machine=".*", group=".*", model=".*", days=30, trend=False):
        seconds = days * 86400
        bucket = 86400 if days > 2 else 3600
        q = targets[title, ref]
        for key, value in {
            "${machine:regex}": machine,
            "${group:regex}": group,
            "${model}": model,
            "${bucket}": bucket,
            "${phase}": now % bucket,
            "${__to:date:seconds}": now,
            "${__from:date:seconds}": now - seconds,
            "${claude_fee}": 100,
            "${codex_fee}": 100,
            "${water}": 1,
            "$__range_s": seconds,
            "$__range": str(seconds) + "s",
        }.items():
            q = q.replace(key, str(value))
        end = now - now % bucket
        path = "query_range" if trend else "query"
        params = {"start": end - seconds, "end": end, "step": bucket} if trend else {"time": now}
        with urlopen(
            vm + "/api/v1/" + path + "?" + urlencode(dict(params, query=q)), timeout=8
        ) as response:
            return json.load(response)["data"]["result"]

    def fetch(*args, **kwargs):
        return [float(row["value"][1]) for row in results(*args, **kwargs)]

    for title, ref in targets:
        fetch(title, ref)
    for days, step in [(30, 86400), (1, 3600)]:
        assert int(results("bucket", days=days)[0]["metric"]["seconds"]) == step
        assert int(results("phase", days=days)[0]["metric"]["seconds"]) == now % step
        for name, value in [("Claude", 234), ("Codex", 233)]:
            series = results(name + " · model volume", days=days, trend=True)
            assert sum(float(v) for row in series for _, v in row["values"]) == value
            assert all(row["values"][-1][0] == now - now % step for row in series)
    assert fetch("Claude · total tokens") == [234]
    assert fetch("Sessions") == [2]
    assert fetch("Sessions", machine="work01") == [0]
    assert fetch("Sessions", machine="work-laptop") == []
    assert fetch("Claude · cache", machine="unattributed") == [0]
    assert fetch("Claude · total tokens", group="personal") == [224]
    assert fetch("Claude · total tokens", model=r"claude-opus-5-5\\[1m\\]") == [220]
    assert fetch("Claude · outside list check · tokens") == [14]
    assert fetch("Claude · reported API value") == [71.5]
    assert fetch("Claude · est. savings") == [-28.5]
    assert math.isclose(fetch("Claude · plan", days=1)[0], 100 / 30)
    assert math.isclose(fetch("Claude · 5m writes")[0], 0.001312)
    assert math.isclose(fetch("Claude · 1h writes")[0], 0.001372)
    assert math.isclose(sum(fetch("Claude · list USD by category · 5m writes")), 0.001312)
    assert fetch("Codex · total tokens") == [233]
    assert fetch("All observed tokens") == [467]
    assert fetch("All observed tokens", group="personal") == [224]
    assert math.isclose(fetch("Water · illustrative US gal")[0], 467 * 0.264172 / 1e6)
    assert fetch("Codex · input") == [202] and fetch("Codex · output") == [24]
    assert fetch("Codex turns") == [2] and fetch("Codex · HTTP attempts") == [3]
    assert fetch("Codex · total tokens", group="personal") == []
    assert sorted(fetch("Codex · last token sample")) == [-1, -1, -1, 0]
    assert fetch("Codex · outside API estimate · tokens") == [7]
    assert fetch("Codex · API model estimate", model="other") == []
    amount = 2 * ((101 - 24 - 6) * 2 + 24 * 0.1 + 6 * 2.5 + 12 * 10) / 1e6
    assert math.isclose(fetch("Codex · API model estimate")[0], amount)
    for tool, value in [("Claude", 71.5), ("Codex", amount)]:
        series = results(tool + " · cumulative API value vs. plan", trend=True)
        assert math.isclose(float(series[0]["values"][-1][1]), value)
    print(
        f"Verified {len(targets)} expressions, both plan comparisons, sparse counters and final buckets."
    )


if __name__ == "__main__":
    queries = definition()
    container = docker(
        "run", "-d", "--rm", "-p", "127.0.0.1::8428", IMAGE, "-memory.allowedBytes=128MiB"
    )
    try:
        url = "http://" + docker("port", container, "8428/tcp")
        time.sleep(1)
        check(url, queries)
    finally:
        docker("rm", "-f", container)
