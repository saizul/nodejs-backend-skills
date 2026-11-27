import json

import pytest

from conftest import FIXTURES, load_script, run_script, write

SKILL = "api-performance"
SCRIPT = "autocannon_summary.py"
mod = load_script(SKILL, SCRIPT)
F = FIXTURES / SKILL


class Args:
    max_p99 = None
    max_p50 = None
    min_rps = None
    max_error_rate = 1.0
    max_regression = 10.0


def test_summarise():
    s = mod.summarise(mod.load_runs(str(F / "orders-slow.json"))[0])
    assert s["name"] == "POST /orders" and s["rps"] == 410.3 and s["p99_ms"] == 310
    assert s["errors"] == 3 and s["timeouts"] == 2 and s["non2xx"] == 41
    assert s["error_rate_pct"] == pytest.approx(100 * 46 / 4108, abs=0.001)
    assert s["status_codes"] == {"201": 4062, "503": 41}


def test_hints():
    s = mod.summarise(mod.load_runs(str(F / "orders-slow.json"))[0])
    text = " ".join(mod.hints(s))
    assert "connection errors" in text and "non-2xx" in text and "tail latency" in text
    base = mod.summarise(mod.load_runs(str(F / "baseline-products.json"))[0])
    assert mod.hints(base) == []


def test_baseline_regression():
    results = mod.analyse([str(F / "current-products.json")], [str(F / "baseline-products.json")], Args())
    r = results[0]
    assert r["delta"]["rps_pct"] == -15.5
    assert r["delta"]["p99_pct"] == pytest.approx(29.2)
    assert len(r["problems"]) == 2
    args = Args()
    args.max_regression = 50
    assert (
        mod.analyse([str(F / "current-products.json")], [str(F / "baseline-products.json")], args)[0]["problems"] == []
    )


def test_budgets():
    args = Args()
    args.max_p99, args.min_rps, args.max_p50 = 20, 5000, 5
    s = mod.summarise(mod.load_runs(str(F / "baseline-products.json"))[0])
    probs = mod.budget_problems(s, args)
    assert len(probs) == 3


def test_ndjson_and_arrays(tmp_path):
    assert len(mod.load_runs(str(F / "ndjson-runs.json"))) == 2
    one = json.loads((F / "baseline-products.json").read_text())
    write(tmp_path, "arr.json", json.dumps([one, one]))
    assert len(mod.load_runs(str(tmp_path / "arr.json"))) == 2
    write(tmp_path, "bad.json", json.dumps({"hello": 1}))
    with pytest.raises(ValueError):
        mod.load_runs(str(tmp_path / "bad.json"))


def test_short_run_hint(tmp_path):
    run = json.loads((F / "baseline-products.json").read_text())
    run["duration"] = 5
    assert any("short" in h for h in mod.hints(mod.summarise(run)))


def test_cli():
    base = str(F / "baseline-products.json")
    cur = str(F / "current-products.json")
    assert run_script(SKILL, SCRIPT, base).returncode == 0
    r = run_script(SKILL, SCRIPT, cur, "--baseline", base)
    assert r.returncode == 1 and "FAIL" in r.stdout
    r = run_script(SKILL, SCRIPT, cur, "--baseline", base, "--markdown", "--max-regression", "40")
    assert r.returncode == 0 and r.stdout.startswith("| Run |") and "(-15.5%)" in r.stdout
    r = run_script(SKILL, SCRIPT, str(F / "orders-slow.json"), "--json", "--max-error-rate", "5")
    data = json.loads(r.stdout)
    assert data["ok"] is True and data["runs"][0]["hints"]
    r = run_script(SKILL, SCRIPT, "-", stdin=(F / "baseline-products.json").read_text())
    assert r.returncode == 0
    assert run_script(SKILL, SCRIPT, "/nonexistent.json").returncode == 2
