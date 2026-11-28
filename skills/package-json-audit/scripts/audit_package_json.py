#!/usr/bin/env python3
"""Audit a Node.js package.json (and its folder) for supply-chain and hygiene risks.

Checks:
  engines.missing / engines.loose        no or unbounded "engines.node"
  lockfile.missing / lockfile.multiple   no lockfile, or lockfiles from several managers
  lockfile.out_of_sync                   package-lock.json root disagrees with package.json (npm ci fails)
  version.unbounded                      "*", "latest", "", "x", ">=1" without an upper bound
  version.url                            git/http/file/github: dependencies (unpinned commit = mutable)
  scripts.pipe_to_shell                  curl/wget ... | sh in an npm script
  scripts.sudo / scripts.rm_root         sudo or rm -rf / in scripts
  scripts.install_hook                   own preinstall/install/postinstall scripts
  scripts.dev_runtime                    "start" runs nodemon/ts-node/tsx watch
  deps.dev_in_prod                       dev tools (eslint, jest, typescript, @types/...) in dependencies
  deps.duplicate                         same package in dependencies and devDependencies
  deps.deprecated                        well-known deprecated packages (request, node-uuid, ...)
  publish.not_private                    no "private": true and no "files" allow-list
  meta.package_manager                   no "packageManager" field (info)
  node_modules.install_scripts           with --node-modules: installed packages that run install scripts

Read-only, offline. Exit codes: 0 = nothing at or above --fail-on, 1 = findings, 2 = error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

SEVERITIES = ["info", "low", "medium", "high"]
LOCKFILES = {
    "package-lock.json": "npm",
    "npm-shrinkwrap.json": "npm",
    "yarn.lock": "yarn",
    "pnpm-lock.yaml": "pnpm",
    "bun.lockb": "bun",
    "bun.lock": "bun",
}
DEP_FIELDS = ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")
DEV_TOOLS = {
    "eslint",
    "prettier",
    "jest",
    "vitest",
    "mocha",
    "chai",
    "sinon",
    "ava",
    "tap",
    "nyc",
    "c8",
    "typescript",
    "ts-node",
    "tsx",
    "nodemon",
    "husky",
    "lint-staged",
    "webpack",
    "webpack-cli",
    "rollup",
    "esbuild",
    "vite",
    "tsup",
    "@swc/core",
    "babel-jest",
    "ts-jest",
    "supertest",
    "@biomejs/biome",
    "concurrently",
    "rimraf",
    "cross-env",
    "@nestjs/cli",
    "@nestjs/testing",
    "@playwright/test",
    "cypress",
    "testcontainers",
    "msw",
    "nock",
}
DEPRECATED = {
    "request": "deprecated since 2020; use fetch (Node 18+), undici or got",
    "request-promise": "deprecated with request; use fetch or undici",
    "node-uuid": "renamed to uuid; or use crypto.randomUUID()",
    "querystring": "use URLSearchParams",
    "bcrypt-nodejs": "unmaintained; use bcrypt or argon2",
    "node-sass": "deprecated; use sass",
    "moment": "in maintenance mode; prefer date-fns, Luxon or Temporal",
    "crypto": "the npm package is a deprecated placeholder; use node:crypto",
    "fastify-helmet": "renamed to @fastify/helmet",
    "fastify-cors": "renamed to @fastify/cors",
    "fastify-rate-limit": "renamed to @fastify/rate-limit",
    "bull": "maintenance mode; new projects should use bullmq",
    "csurf": "deprecated; use a maintained CSRF library or Origin checks",
}
INSTALL_HOOKS = ("preinstall", "install", "postinstall")
PIPE_SHELL_RE = re.compile(r"\b(?:curl|wget)\b[^|;&]*\|\s*(?:sudo\s+)?(?:ba|z|da)?sh\b")


@dataclass
class Finding:
    rule: str
    severity: str
    where: str
    message: str
    fix: str = ""


def version_problem(spec: str) -> tuple[str, str] | None:
    """Return (rule, reason) when a version spec is unbounded or mutable."""
    s = spec.strip()
    low = s.lower()
    if low in ("", "*", "latest", "x", "next") or re.fullmatch(r"x(\.x)*|\*(\.\*)*", low):
        return "version.unbounded", f"'{spec}' accepts any version"
    if low.startswith(("workspace:", "npm:", "catalog:", "link:", "portal:")):
        return None
    if re.match(r"^(git\+|git:|github:|gitlab:|bitbucket:|https?:|file:)", low) or re.match(
        r"^[\w.-]+/[\w.-]+(#.*)?$", s
    ):
        if re.search(r"#[0-9a-f]{40}$", low) or low.startswith("file:"):
            return None
        return "version.url", f"'{spec}' points at a URL/branch that can change"
    if re.match(r"^>=?\s*\d", s) and "<" not in s and "||" not in s:
        return "version.unbounded", f"'{spec}' has no upper bound (installs future majors)"
    return None


def audit(pkg: dict, folder: Path | None, scan_node_modules: bool = False) -> list[Finding]:
    out: list[Finding] = []
    add = out.append

    engines = pkg.get("engines") or {}
    node = engines.get("node") if isinstance(engines, dict) else None
    if not node:
        add(
            Finding(
                "engines.missing",
                "medium",
                "engines",
                "no engines.node: installs and CI may use an unsupported Node",
                'add "engines": { "node": ">=22" } (match your Dockerfile/CI) and engine-strict=true in .npmrc',
            )
        )
    elif str(node).strip() in ("*", ">=0", ">=0.10", "x", ""):
        add(
            Finding(
                "engines.loose",
                "low",
                "engines.node",
                f"engines.node '{node}' allows any version",
                "set the lowest active LTS you test on, e.g. >=20",
            )
        )

    if folder is not None:
        present = sorted(name for name in LOCKFILES if (folder / name).is_file())
        workspace_root = any((p / name).is_file() for p in folder.parents for name in LOCKFILES)
        if not present and not workspace_root:
            add(
                Finding(
                    "lockfile.missing",
                    "high",
                    "lockfile",
                    "no lockfile: every install can resolve different code",
                    "commit package-lock.json (or pnpm-lock.yaml / yarn.lock) and install with npm ci",
                )
            )
        if "package-lock.json" in present:
            out += npm_lock_drift(pkg, folder / "package-lock.json")
        managers = {LOCKFILES[n] for n in present}
        if len(managers) > 1:
            add(
                Finding(
                    "lockfile.multiple",
                    "medium",
                    "lockfile",
                    f"lockfiles from several managers: {', '.join(present)}",
                    "keep one package manager; delete the others and set packageManager",
                )
            )

    scripts = pkg.get("scripts") or {}
    for name, cmd in scripts.items() if isinstance(scripts, dict) else []:
        cmd = str(cmd)
        where = f"scripts.{name}"
        if PIPE_SHELL_RE.search(cmd):
            add(
                Finding(
                    "scripts.pipe_to_shell",
                    "high",
                    where,
                    "downloads and executes a remote script",
                    "vendor the script or pin it by checksum; never pipe the network into a shell",
                )
            )
        if re.search(r"(?<![\w-])sudo\s", cmd):
            add(Finding("scripts.sudo", "medium", where, "npm script uses sudo", "scripts must not need root"))
        if re.search(r"\brm\s+-[a-z]*r[a-z]*f?[a-z]*\s+(?:/|~|\$HOME)(?:\s|$)", cmd):
            add(
                Finding(
                    "scripts.rm_root",
                    "high",
                    where,
                    "rm -rf on / or the home directory",
                    "use rimraf on a project path",
                )
            )
        if name in INSTALL_HOOKS:
            sev = "low" if pkg.get("private") else "medium"
            add(
                Finding(
                    "scripts.install_hook",
                    sev,
                    where,
                    f"'{name}' runs on every install of this package",
                    "prefer 'prepare' or an explicit setup script; consumers increasingly run with --ignore-scripts",
                )
            )
        if name == "start" and re.search(r"\b(nodemon|ts-node|ts-node-dev|tsx\s+watch|node\s+--watch)\b", cmd):
            add(
                Finding(
                    "scripts.dev_runtime",
                    "medium",
                    where,
                    "start script uses a dev runner",
                    'compile first; "start": "node dist/server.js", keep the watcher in "dev"',
                )
            )

    deps = pkg.get("dependencies") or {}
    dev = pkg.get("devDependencies") or {}
    for field in DEP_FIELDS:
        for name, spec in (pkg.get(field) or {}).items():
            prob = version_problem(str(spec))
            if prob:
                sev = "high" if prob[0] == "version.unbounded" and field == "dependencies" else "medium"
                fix = (
                    "use a caret range (^1.2.3) and rely on the lockfile"
                    if prob[0] == "version.unbounded"
                    else "pin to a full commit SHA (#<40 hex>) or publish the package to a (private) registry"
                )
                add(Finding(prob[0], sev, f"{field}.{name}", prob[1], fix))
            if name in DEPRECATED and field != "peerDependencies":
                add(Finding("deps.deprecated", "low", f"{field}.{name}", DEPRECATED[name], "plan a replacement"))
    for name in sorted(deps):
        if name in DEV_TOOLS or name.startswith("@types/"):
            add(
                Finding(
                    "deps.dev_in_prod",
                    "low",
                    f"dependencies.{name}",
                    f"'{name}' is a dev tool in dependencies",
                    "move it to devDependencies (npm i -D) so production installs stay small",
                )
            )
        if name in dev:
            add(
                Finding(
                    "deps.duplicate",
                    "low",
                    f"dependencies.{name}",
                    "listed in dependencies and devDependencies",
                    "keep one entry",
                )
            )

    if not pkg.get("private") and "files" not in pkg and "publishConfig" not in pkg:
        add(
            Finding(
                "publish.not_private",
                "low",
                "private",
                'no "private": true and no "files" allow-list',
                'apps: add "private": true; libraries: add "files": ["dist"] so .env/tests are never published',
            )
        )
    if not pkg.get("packageManager"):
        add(
            Finding(
                "meta.package_manager",
                "info",
                "packageManager",
                "no packageManager field",
                'add e.g. "packageManager": "pnpm@10.x" (Corepack) so everyone uses the same manager',
            )
        )

    if scan_node_modules and folder is not None:
        out += node_modules_scripts(folder / "node_modules")
    return out


LOCK_FIELDS = ("dependencies", "devDependencies", "optionalDependencies")


def npm_lock_drift(pkg: dict, lock_path: Path) -> list[Finding]:
    """Compare package.json ranges with the root entry of a v2/v3 package-lock.json.

    npm records the ranges from package.json under packages[""]; `npm ci` refuses to
    install when they differ, so a stale lockfile breaks CI and Docker builds.
    """
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return [
            Finding(
                "lockfile.out_of_sync",
                "medium",
                "package-lock.json",
                "package-lock.json is not valid JSON (merge conflict markers?)",
                "resolve the conflict and run npm install to regenerate it",
            )
        ]
    root = (lock.get("packages") or {}).get("") if isinstance(lock, dict) else None
    if not isinstance(root, dict):
        return []  # lockfileVersion 1 has no root entry; nothing reliable to compare
    out = []
    for field in LOCK_FIELDS:
        want = pkg.get(field) or {}
        have = root.get(field) or {}
        if not isinstance(want, dict) or not isinstance(have, dict):
            continue
        for name in sorted(set(want) | set(have)):
            if name not in have:
                problem = f"'{name}' is in package.json {field} but not in the lockfile"
            elif name not in want:
                problem = f"'{name}' is in the lockfile {field} but no longer in package.json"
            elif str(want[name]) != str(have[name]):
                problem = f"'{name}' is '{want[name]}' in package.json but '{have[name]}' in the lockfile"
            else:
                continue
            out.append(
                Finding(
                    "lockfile.out_of_sync",
                    "medium",
                    f"{field}.{name}",
                    problem + "; npm ci will refuse to install",
                    "run npm install and commit package.json together with package-lock.json",
                )
            )
    return out


def node_modules_scripts(nm: Path) -> list[Finding]:
    """Installed packages that declare install-time scripts (top level and one scope deep)."""
    out = []
    if not nm.is_dir():
        return out
    candidates = []
    for entry in sorted(nm.iterdir()):
        if entry.name.startswith("@") and entry.is_dir():
            candidates += sorted(entry.iterdir())
        elif not entry.name.startswith("."):
            candidates.append(entry)
    for d in candidates:
        pj = d / "package.json"
        if not pj.is_file():
            continue
        try:
            data = json.loads(pj.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        hooks = [h for h in INSTALL_HOOKS if h in (data.get("scripts") or {})]
        if hooks:
            out.append(
                Finding(
                    "node_modules.install_scripts",
                    "info",
                    f"node_modules/{data.get('name', d.name)}",
                    f"runs {', '.join(hooks)} on install",
                    "expected for native modules (esbuild, sharp, bcrypt); review unknown ones, "
                    "consider npm ci --ignore-scripts plus an allow-list",
                )
            )
    return out


def load(path: Path) -> tuple[dict, Path]:
    pj = path / "package.json" if path.is_dir() else path
    data = json.loads(pj.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{pj}: not a JSON object")
    return data, pj.parent


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="Audit package.json for supply-chain and hygiene risks (read-only, offline).",
        epilog="Exit codes: 0 = clean, 1 = findings at or above --fail-on, 2 = error.",
    )
    p.add_argument("paths", nargs="*", default=["."], help="package.json files or folders (default .)")
    p.add_argument("--node-modules", action="store_true", help="also list installed packages with install scripts")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.add_argument("--fail-on", default="medium", choices=[*SEVERITIES, "none"])
    p.add_argument("--min-severity", default="info", choices=SEVERITIES)
    p.add_argument("--ignore", action="append", default=[], help="rule id or prefix to skip (repeatable)")
    args = p.parse_args(argv)
    results = []
    for raw in args.paths:
        try:
            pkg, folder = load(Path(raw))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"error: {raw}: {exc}", file=sys.stderr)
            return 2
        fs = [
            f
            for f in audit(pkg, folder, args.node_modules)
            if SEVERITIES.index(f.severity) >= SEVERITIES.index(args.min_severity)
            and not any(f.rule.startswith(i) for i in args.ignore)
        ]
        fs.sort(key=lambda f: -SEVERITIES.index(f.severity))
        results.append(
            {"package": pkg.get("name", str(folder)), "path": str(folder), "findings": [asdict(f) for f in fs]}
        )
    counts = {s: sum(1 for r in results for f in r["findings"] if f["severity"] == s) for s in SEVERITIES}
    if args.json:
        print(json.dumps({"packages": results, "summary": counts}, indent=2))
    else:
        for r in results:
            print(f"== {r['package']} ({r['path']}): {len(r['findings'])} finding(s)")
            for f in r["findings"]:
                print(f"  {f['severity'].upper():6} {f['rule']:26} {f['where']}: {f['message']}")
                if f["fix"]:
                    print(f"         fix: {f['fix']}")
        print("\n" + ", ".join(f"{counts[s]} {s}" for s in reversed(SEVERITIES)))
    if args.fail_on == "none":
        return 0
    rank = SEVERITIES.index(args.fail_on)
    return 1 if any(SEVERITIES.index(f["severity"]) >= rank for r in results for f in r["findings"]) else 0


if __name__ == "__main__":
    sys.exit(main())
