#!/usr/bin/env python3
"""Summarise autocannon JSON results, compare with a baseline and enforce budgets.

Input: files written by `autocannon --json ... > run.json` (one result object, or an
array of them). For each run prints requests/s, latency p50/p90/p99/max, error rate
and status codes, plus diagnostic hints (short runs, tail latency, errors, saturation).

Budgets (exit 1 when broken): --max-p99, --max-p50 (ms), --min-rps, --max-error-rate (%).
Baseline: --baseline old.json; runs are matched by title, then URL; a regression is a
drop in requests/s or a rise in p99 larger than --max-regression percent (default 10).

Read-only, offline. Exit codes: 0 = within budget, 1 = budget/regression broken, 2 = error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def load_runs(path: str) -> list[dict]:
    text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    text = text.strip()
    try:
        data = json.loads(text)
        runs = data if isinstance(data, list) else [data]
    except json.JSONDecodeError:
        # autocannon output appended run after run: one JSON object per line
        runs = [json.loads(line) for line in text.splitlines() if line.strip().startswith("{")]
    out = []
    for r in runs:
        if not isinstance(r, dict) or "latency" not in r or "requests" not in r:
            raise ValueError(f"{path}: not an autocannon JSON result (needs 'latency' and 'requests')")
        out.append(r)
    return out


def summarise(run: dict) -> dict:
    lat, req = run.get("latency") or {}, run.get("requests") or {}
    total = int(req.get("total") or 0)
    errors = int(run.get("errors") or 0)
    timeouts = int(run.get("timeouts") or 0)
    non2xx = int(run.get("non2xx") or 0)
    attempts = total + errors + timeouts
    codes = {k: v.get("count", 0) for k, v in (run.get("statusCodeStats") or {}).items() if isinstance(v, dict)}
    if not codes:
        codes = {k: run[k] for k in ("1xx", "2xx", "3xx", "4xx", "5xx") if run.get(k)}
    return {
        "name": run.get("title") or run.get("url") or "run",
        "url": run.get("url", ""),
        "connections": run.get("connections"),
        "pipelining": run.get("pipelining", 1),
        "duration_s": round(float(run.get("duration") or 0), 2),
        "rps": round(float(req.get("average") or req.get("mean") or 0), 1),
        "requests": total,
        "p50_ms": lat.get("p50"),
        "p90_ms": lat.get("p90"),
        "p99_ms": lat.get("p99"),
        "max_ms": lat.get("max"),
        "mean_ms": lat.get("average") or lat.get("mean"),
        "errors": errors,
        "timeouts": timeouts,
        "non2xx": non2xx,
        "error_rate_pct": round(100.0 * (errors + timeouts + non2xx) / attempts, 3) if attempts else 0.0,
        "status_codes": codes,
        "throughput_mb_s": round(float((run.get("throughput") or {}).get("average") or 0) / 1_048_576, 2),
    }


def hints(s: dict) -> list[str]:
    out = []
    if s["duration_s"] and s["duration_s"] < 10:
        out.append(f"run is short ({s['duration_s']}s): use -d 30 and a warm-up run so JIT and pools settle")
    if s["errors"] or s["timeouts"]:
        out.append(
            "connection errors/timeouts: server overloaded, too many connections for the pool, "
            "or keep-alive/ulimit limits; lower -c or check server logs"
        )
    if s["non2xx"]:
        out.append(
            f"{s['non2xx']} non-2xx responses {s['status_codes']}: a fast 4xx/5xx is not a fast endpoint; "
            "fix the request (auth header, body) or the error first"
        )
    p50, p99 = s["p50_ms"], s["p99_ms"]
    if p50 and p99 and p99 > 10 * max(p50, 1):
        out.append(
            f"tail latency p99 {p99}ms is >10x p50 {p50}ms: look for event loop blocking (sync JSON/crypto/regex), "
            "GC pauses, or pool waits (DB/HTTP agents); run clinic doctor / --cpu-prof"
        )
    if s["rps"] and s["connections"] and s["mean_ms"]:
        expected = 1000.0 * s["connections"] * (s["pipelining"] or 1) / max(s["mean_ms"], 0.001)
        if expected > 0 and abs(expected - s["rps"]) / expected < 0.2 and s["mean_ms"] > 50:
            out.append(
                "throughput is bounded by latency x connections (saturated): adding connections only adds "
                "queueing; profile the slow part"
            )
    return out


def pct(new: float, old: float) -> float | None:
    if not old:
        return None
    return round(100.0 * (new - old) / old, 1)


def compare(cur: dict, base: dict, max_regression: float) -> tuple[dict, list[str]]:
    delta = {
        "rps_pct": pct(cur["rps"], base["rps"]),
        "p50_pct": pct(cur["p50_ms"] or 0, base["p50_ms"] or 0),
        "p99_pct": pct(cur["p99_ms"] or 0, base["p99_ms"] or 0),
        "error_rate_pp": round(cur["error_rate_pct"] - base["error_rate_pct"], 3),
    }
    problems = []
    if delta["rps_pct"] is not None and delta["rps_pct"] < -max_regression:
        problems.append(f"requests/s changed {delta['rps_pct']}% ({base['rps']} -> {cur['rps']})")
    if delta["p99_pct"] is not None and delta["p99_pct"] > max_regression:
        problems.append(f"p99 changed +{delta['p99_pct']}% ({base['p99_ms']}ms -> {cur['p99_ms']}ms)")
    if delta["error_rate_pp"] > 0.1:
        problems.append(f"error rate rose {delta['error_rate_pp']} points")
    return delta, problems


def budget_problems(s: dict, args) -> list[str]:
    out = []
    if args.max_p99 is not None and (s["p99_ms"] or 0) > args.max_p99:
        out.append(f"p99 {s['p99_ms']}ms > budget {args.max_p99}ms")
    if args.max_p50 is not None and (s["p50_ms"] or 0) > args.max_p50:
        out.append(f"p50 {s['p50_ms']}ms > budget {args.max_p50}ms")
    if args.min_rps is not None and s["rps"] < args.min_rps:
        out.append(f"{s['rps']} req/s < budget {args.min_rps}")
    if args.max_error_rate is not None and s["error_rate_pct"] > args.max_error_rate:
        out.append(f"error rate {s['error_rate_pct']}% > budget {args.max_error_rate}%")
    return out


def analyse(paths: list[str], baseline: list[str], args) -> list[dict]:
    base_runs = {}
    for b in baseline:
        for r in load_runs(b):
            s = summarise(r)
            base_runs[s["name"]] = s
            base_runs.setdefault(s["url"], s)
    results = []
    for path in paths:
        for r in load_runs(path):
            s = summarise(r)
            item = {"file": path, **s, "hints": hints(s), "problems": budget_problems(s, args)}
            base = base_runs.get(s["name"]) or base_runs.get(s["url"])
            if base:
                item["baseline"] = {k: base[k] for k in ("rps", "p50_ms", "p99_ms", "error_rate_pct")}
                item["delta"], regress = compare(s, base, args.max_regression)
                item["problems"] += regress
            results.append(item)
    return results


def fmt_delta(v: float | None) -> str:
    return "" if v is None else f" ({v:+.1f}%)"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="Summarise autocannon --json results, compare to a baseline, check budgets (read-only).",
        epilog="Exit codes: 0 = within budget, 1 = budget or regression broken, 2 = error.",
    )
    p.add_argument("results", nargs="+", help="autocannon JSON files (or - for stdin)")
    p.add_argument("--baseline", action="append", default=[], help="baseline autocannon JSON (repeatable)")
    p.add_argument("--max-regression", type=float, default=10.0, help="allowed %% change vs baseline (default 10)")
    p.add_argument("--max-p99", type=float, help="p99 latency budget in ms")
    p.add_argument("--max-p50", type=float, help="p50 latency budget in ms")
    p.add_argument("--min-rps", type=float, help="minimum average requests/s")
    p.add_argument("--max-error-rate", type=float, default=1.0, help="max %% errors+timeouts+non2xx (default 1)")
    p.add_argument("--markdown", action="store_true", help="print a Markdown table (for PR comments)")
    p.add_argument("--json", action="store_true", help="print JSON")
    args = p.parse_args(argv)
    try:
        results = analyse(args.results, args.baseline, args)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    failed = any(r["problems"] for r in results)
    if args.json:
        print(json.dumps({"runs": results, "ok": not failed}, indent=2))
    elif args.markdown:
        print("| Run | req/s | p50 ms | p90 ms | p99 ms | max ms | errors % | status |")
        print("| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |")
        for r in results:
            d = r.get("delta", {})
            status = "FAIL: " + "; ".join(r["problems"]) if r["problems"] else "ok"
            print(
                f"| {r['name']} | {r['rps']}{fmt_delta(d.get('rps_pct'))} | {r['p50_ms']} | {r['p90_ms']} | "
                f"{r['p99_ms']}{fmt_delta(d.get('p99_pct'))} | {r['max_ms']} | {r['error_rate_pct']} | {status} |"
            )
    else:
        for r in results:
            d = r.get("delta", {})
            print(f"== {r['name']}  ({r['connections']} connections, {r['duration_s']}s, {r['requests']} requests)")
            print(f"   req/s   {r['rps']}{fmt_delta(d.get('rps_pct'))}   throughput {r['throughput_mb_s']} MB/s")
            print(
                f"   latency p50 {r['p50_ms']}ms{fmt_delta(d.get('p50_pct'))}  p90 {r['p90_ms']}ms  "
                f"p99 {r['p99_ms']}ms{fmt_delta(d.get('p99_pct'))}  max {r['max_ms']}ms"
            )
            print(
                f"   errors  {r['error_rate_pct']}%  (errors {r['errors']}, timeouts {r['timeouts']}, non-2xx {r['non2xx']})"
            )
            for prob in r["problems"]:
                print(f"   FAIL  {prob}")
            for h in r["hints"]:
                print(f"   hint  {h}")
        print("\nresult: " + ("FAIL" if failed else "ok"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
