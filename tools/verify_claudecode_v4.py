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
from claudecode_v4 import CLAUDE, CODEX, COST, DS, OUT, REQUESTS, TURNS, render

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
    ds, *_, models = dash["templating"]["list"]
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
    targets["model picker", "A"] = models["query"].removeprefix("query_result(")[:-1]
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
    emit(TURNS, codex, [1, 1])
    emit(REQUESTS, codex, [2, 1])
    with urlopen(vm + "/api/v1/import", data="\n".join(lines).encode(), timeout=5) as response:
        assert response.status == 204
    with urlopen(vm + "/internal/force_flush", timeout=5):
        pass

    def fetch(title, ref="A", machine=".*", group=".*", model=".*"):
        q = (
            targets[title, ref]
            .replace("${machine:regex}", machine)
            .replace("${group:regex}", group)
            .replace("${model}", model)
            .replace("$__interval", "1h")
            .replace("$__range", "24h")
        )
        params = urlencode({"time": now, "query": q, "nocache": 1})
        with urlopen(vm + "/api/v1/query?" + params, timeout=5) as response:
            return [float(row["value"][1]) for row in json.load(response)["data"]["result"]]

    for title, ref in targets:
        fetch(title, ref)
    assert fetch("Claude · total tokens") == [234]
    assert fetch("Claude · sessions") == [2]
    assert fetch("Claude · sessions", machine="work01") == [0]
    assert fetch("Claude · sessions", machine="work-laptop") == []
    assert fetch("Claude · cache", machine="unattributed") == [0]
    assert fetch("Claude · total tokens", group="personal") == [224]
    assert fetch("Claude · total tokens", model=r"claude-opus-5-5\\[1m\\]") == [220]
    assert fetch("Unpriced tokens") == [14]
    assert fetch("Reported estimate") == [0.5]
    assert math.isclose(fetch("Priced · 5m writes")[0], 0.001312)
    assert math.isclose(fetch("Priced · 1h writes")[0], 0.001372)
    assert fetch("Codex · total tokens") == [226]
    assert fetch("Codex · input") == [202] and fetch("Codex · output") == [24]
    assert fetch("Codex · turns") == [2] and fetch("Codex · HTTP attempts") == [3]
    assert fetch("Codex · total tokens", group="personal") == []
    assert sorted(fetch("Codex · last token sample")) == [-1, -1, -1, 0]
    print(f"Verified {len(targets)} queries, attribution, sessions, cost coverage and token accounting.")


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
