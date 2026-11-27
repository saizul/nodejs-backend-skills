#!/usr/bin/env python3
"""Triage `npm audit --json` output into an action plan.

Reads the npm 7+ report (auditReportVersion 2) and the older advisories format
(npm 6, `pnpm audit --json`). Groups vulnerable packages by what to do:

  auto_fix       `npm audit fix` resolves it without a semver-major upgrade
  major_upgrade  fix needs a breaking upgrade of a direct dependency (named)
  no_fix         no fixed version in range: override, replace or accept with a reason
  dev_only       present in the full report but not in --prod (npm audit --omit=dev)

Read-only; does not run npm. Produce the input yourself:
  npm audit --json > audit.json
  npm audit --omit=dev --json > audit-prod.json   (optional, enables dev_only)

Exit codes: 0 = nothing at or above --fail-on, 1 = findings, 2 = error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

LEVELS = ["info", "low", "moderate", "high", "critical"]


def _level(s: str) -> str:
    s = (s or "info").lower()
    return "moderate" if s == "medium" else s if s in LEVELS else "info"


def parse(report: dict) -> list[dict]:
    """Normalise an npm/pnpm audit report into one entry per vulnerable package."""
    if not isinstance(report, dict):
        raise ValueError("audit report must be a JSON object")
    if "error" in report and "vulnerabilities" not in report and "advisories" not in report:
        err = report["error"]
        raise ValueError(f"npm reported an error: {err.get('summary', err) if isinstance(err, dict) else err}")
    entries: list[dict] = []
    if isinstance(report.get("vulnerabilities"), dict) and "advisories" not in report:
        vulns = report["vulnerabilities"]
        for name, v in vulns.items():
            advisories = [x for x in v.get("via", []) if isinstance(x, dict)]
            via_pkgs = sorted({x for x in v.get("via", []) if isinstance(x, str)})
            fix = v.get("fixAvailable")
            if fix is True:
                action, target = "auto_fix", ""
            elif isinstance(fix, dict):
                major = bool(fix.get("isSemVerMajor"))
                action = "major_upgrade" if major else "auto_fix"
                target = f"{fix.get('name')}@{fix.get('version')}"
            else:
                action, target = "no_fix", ""
            entries.append(
                {
                    "package": name,
                    "severity": _level(v.get("severity")),
                    "direct": bool(v.get("isDirect")),
                    "range": v.get("range", ""),
                    "titles": sorted({a.get("title", "") for a in advisories if a.get("title")}),
                    "urls": sorted({a.get("url", "") for a in advisories if a.get("url")}),
                    "via": via_pkgs,
                    "root_causes": sorted(_roots(name, vulns)),
                    "nodes": v.get("nodes", [])[:5],
                    "action": action,
                    "fix_target": target,
                }
            )
    elif isinstance(report.get("advisories"), dict):
        actions = report.get("actions") or []
        by_id: dict[int, dict] = {}
        for a in actions:
            for res in a.get("resolves", []):
                by_id[res.get("id")] = a
        grouped: dict[str, dict] = {}
        for adv_id, adv in report["advisories"].items():
            name = adv.get("module_name", "?")
            act = by_id.get(adv.get("id", int(adv_id) if str(adv_id).isdigit() else adv_id))
            patched = adv.get("patched_versions", "")
            if act and act.get("action") in ("install", "update"):
                action = "major_upgrade" if act.get("isMajor") else "auto_fix"
                target = f"{act.get('module')}@{act.get('target')}" if act.get("target") else ""
            elif patched and patched not in ("<0.0.0", ""):
                action, target = "auto_fix", f"{name}@{patched}"
            else:
                action, target = "no_fix", ""
            paths = [p for f in adv.get("findings", []) for p in f.get("paths", [])]
            e = grouped.setdefault(
                name,
                {
                    "package": name,
                    "severity": "info",
                    "direct": any(">" not in p for p in paths),
                    "range": adv.get("vulnerable_versions", ""),
                    "titles": [],
                    "urls": [],
                    "via": [],
                    "root_causes": [name],
                    "nodes": paths[:5],
                    "action": action,
                    "fix_target": target,
                },
            )
            if LEVELS.index(_level(adv.get("severity"))) > LEVELS.index(e["severity"]):
                e["severity"] = _level(adv.get("severity"))
            e["titles"] = sorted(set(e["titles"]) | {adv.get("title", "")} - {""})
            e["urls"] = sorted(set(e["urls"]) | {adv.get("url", "")} - {""})
        entries = list(grouped.values())
    else:
        raise ValueError("not an npm/pnpm audit JSON report (no 'vulnerabilities' or 'advisories')")
    entries.sort(key=lambda e: (-LEVELS.index(e["severity"]), not e["direct"], e["package"]))
    return entries


def _roots(name: str, vulns: dict, seen: set | None = None) -> set[str]:
    """Follow string 'via' links down to the packages that carry the advisory."""
    seen = seen or set()
    if name in seen:
        return set()
    seen.add(name)
    v = vulns.get(name) or {}
    if any(isinstance(x, dict) for x in v.get("via", [])):
        return {name}
    out: set[str] = set()
    for x in v.get("via", []):
        if isinstance(x, str):
            out |= _roots(x, vulns, seen)
    return out or {name}


def mark_dev_only(entries: list[dict], prod_entries: list[dict]) -> None:
    prod = {e["package"] for e in prod_entries}
    for e in entries:
        if e["package"] not in prod:
            e["fix_action"] = e["action"]
            e["action"] = "dev_only"


def plan(entries: list[dict]) -> dict:
    groups = {k: [e for e in entries if e["action"] == k] for k in ("auto_fix", "major_upgrade", "no_fix", "dev_only")}
    counts = {lvl: sum(1 for e in entries if e["severity"] == lvl) for lvl in LEVELS}
    return {"summary": counts, "total": len(entries), "groups": groups}


ADVICE = {
    "auto_fix": "run `npm audit fix` (no --force), then run the tests and commit the lockfile",
    "major_upgrade": "upgrade the named direct dependency on its own branch; read its changelog",
    "no_fix": "no fixed version: check if the vulnerable code path is reachable; use package.json "
    "'overrides' to force a patched transitive version, replace the package, or record an accepted risk",
    "dev_only": "only in devDependencies: lower priority unless it runs in CI with secrets or builds shipped code",
}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="Turn `npm audit --json` output into a prioritised fix plan (read-only).",
        epilog="Exit codes: 0 = nothing at or above --fail-on, 1 = findings, 2 = error.",
    )
    p.add_argument("report", help="npm audit --json output file, or - for stdin")
    p.add_argument("--prod", help="npm audit --omit=dev --json output; marks dev-only packages")
    p.add_argument("--min-severity", default="low", choices=LEVELS, help="hide below this (default low)")
    p.add_argument("--fail-on", default="high", choices=[*LEVELS, "none"], help="default high")
    p.add_argument("--json", action="store_true", help="print JSON")
    args = p.parse_args(argv)
    try:
        raw = sys.stdin.read() if args.report == "-" else Path(args.report).read_text(encoding="utf-8")
        entries = parse(json.loads(raw))
        if args.prod:
            mark_dev_only(entries, parse(json.loads(Path(args.prod).read_text(encoding="utf-8"))))
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    entries = [e for e in entries if LEVELS.index(e["severity"]) >= LEVELS.index(args.min_severity)]
    result = plan(entries)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        s = result["summary"]
        print(
            f"npm audit triage: {result['total']} vulnerable package(s) - "
            + ", ".join(f"{s[lvl]} {lvl}" for lvl in reversed(LEVELS))
        )
        for group, items in result["groups"].items():
            if not items:
                continue
            print(f"\n## {group} ({len(items)}): {ADVICE[group]}")
            for e in items:
                kind = "direct" if e["direct"] else "transitive" + (" via " + ", ".join(e["via"]) if e["via"] else "")
                target = f" -> {e['fix_target']}" if e["fix_target"] else ""
                print(f"  {e['severity'].upper():9} {e['package']} {e['range']} ({kind}){target}")
                for t in e["titles"][:3]:
                    print(f"            {t}")
    if args.fail_on == "none":
        return 0
    rank = LEVELS.index(args.fail_on)
    relevant = [e for e in entries if e["action"] != "dev_only"]
    return 1 if any(LEVELS.index(e["severity"]) >= rank for e in relevant) else 0


if __name__ == "__main__":
    sys.exit(main())
