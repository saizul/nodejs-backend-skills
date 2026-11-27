#!/usr/bin/env python3
"""Check a Node.js service's deployment files and lifecycle code.

Looks in a project folder for Dockerfile(s), .dockerignore, PM2 ecosystem files,
systemd units (*.service) and JS/TS source.

  docker.*      base image tag, root user, npm install vs npm ci, dev deps in the final
                image, NODE_ENV, npm start / shell-form CMD (signals), secrets in ENV/ARG,
                COPY before install, ADD URLs, HEALTHCHECK, init process
  dockerignore.* missing file, node_modules / .env / .git not excluded
  app.*         no SIGTERM handling, SIGTERM without server.close, no health endpoint,
                listening on localhost inside a container (incl. Fastify's default host)
  pm2.*         watch in production, no kill_timeout, no wait_ready with cluster
  systemd.*     runs as root, no Restart=, secrets in Environment=, npm in ExecStart,
                missing hardening

Read-only. Exit codes: 0 = nothing at or above --fail-on, 1 = findings, 2 = error.
"""

from __future__ import annotations

import argparse
import bisect
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

SEVERITIES = ["info", "low", "medium", "high"]
SOURCE_EXT = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx"}
DEFAULT_EXCLUDES = {
    "node_modules",
    "dist",
    "build",
    "coverage",
    ".git",
    ".next",
    ".nuxt",
    ".output",
    ".turbo",
    ".cache",
    "out",
    "vendor",
}
IGNORE_MARK = "nodeskills-ignore"
REGEX_PREV = set("(,=:[!&|?{};+-*%<>~^")


@dataclass
class Finding:
    rule: str
    severity: str
    file: str
    line: int
    message: str
    fix: str = ""


def strip_comments(text: str, blank_strings: bool = False) -> str:
    """Blank out // and /* */ comments (and string contents if asked); keep offsets and newlines."""
    out = list(text)
    n = len(text)
    i = 0
    state = "code"
    last = ""
    tpl: list[int] = []
    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if state == "code":
            if c == "/" and nxt == "/":
                j = text.find("\n", i)
                j = n if j == -1 else j
                for k in range(i, j):
                    out[k] = " "
                i = j
                continue
            if c == "/" and nxt == "*":
                j = text.find("*/", i + 2)
                j = n if j == -1 else j + 2
                for k in range(i, j):
                    if out[k] != "\n":
                        out[k] = " "
                i = j
                continue
            if c in "'\"`":
                state = c
            elif c == "/" and (last == "" or last in REGEX_PREV):
                state = "re"
            elif c == "{" and tpl:
                tpl[-1] += 1
            elif c == "}" and tpl:
                if tpl[-1] == 0:
                    tpl.pop()
                    state = "`"
                else:
                    tpl[-1] -= 1
            if not c.isspace():
                last = c
            i += 1
            continue
        in_string = state in ("'", '"', "`")
        if c == "\\":
            if blank_strings and in_string:
                out[i] = " "
                if i + 1 < n and text[i + 1] != "\n":
                    out[i + 1] = " "
            i += 2
            continue
        if blank_strings and in_string and c not in (state, "\n") and not (state == "`" and c == "$" and nxt == "{"):
            out[i] = " "
        if state in ("'", '"'):
            if c in (state, "\n"):
                state, last = "code", "a"
        elif state == "`":
            if c == "`":
                state, last = "code", "a"
            elif c == "$" and nxt == "{":
                tpl.append(0)
                state, last = "code", "{"
                i += 2
                continue
        elif state == "re":
            if c == "[":
                state = "reclass"
            elif c in "/\n":
                state, last = "code", "a"
        elif state == "reclass" and c == "]":
            state = "re"
        i += 1
    return "".join(out)


def call_args(code: str, open_idx: int, limit: int = 4000) -> str:
    """Text between the parenthesis at open_idx and its matching close (best effort)."""
    depth = 0
    quote = ""
    end = min(len(code), open_idx + limit)
    i = open_idx
    while i < end:
        c = code[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote:
                quote = ""
        elif c in "'\"`":
            quote = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth == 0:
                return code[open_idx + 1 : i]
        i += 1
    return code[open_idx + 1 : end]


class Source:
    """One source file: raw text, comment-free code and line lookup."""

    def __init__(self, path: Path, label: str, text: str):
        self.path = path
        self.label = label
        self.text = text
        self.code = strip_comments(text)
        self.bare = strip_comments(text, blank_strings=True)
        self.lines = text.splitlines()
        self._starts = [0] + [m.end() for m in re.finditer(r"\n", text)]

    def line_of(self, idx: int) -> int:
        return bisect.bisect_right(self._starts, idx)

    def ignored(self, line: int, rule: str) -> bool:
        for ln in (line, line - 1):
            if 1 <= ln <= len(self.lines):
                raw = self.lines[ln - 1]
                if IGNORE_MARK in raw:
                    rest = raw.split(IGNORE_MARK, 1)[1].strip(" :*/-")
                    if not rest or any(rule.startswith(r) for r in re.split(r"[\s,]+", rest) if r):
                        return True
        return False


def iter_sources(paths: list[str], excludes: set[str], include_tests: bool = True) -> list[Source]:
    """Collect JS/TS files from files and directories (skips node_modules, dist, ...)."""
    out: list[Source] = []
    for raw in paths:
        p = Path(raw)
        if not p.exists():
            raise OSError(f"{raw}: no such file or directory")
        files = [p] if p.is_file() else sorted(f for f in p.rglob("*") if f.is_file())
        for f in files:
            rel = f.relative_to(p) if p.is_dir() else Path(f.name)
            if any(part in excludes for part in rel.parts[:-1]) or f.suffix not in SOURCE_EXT:
                continue
            if f.name.endswith(".d.ts"):
                continue
            if not include_tests and is_test_file(rel):
                continue
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            out.append(Source(f, str(f if p.is_file() else Path(raw) / rel), text))
    return out


def is_test_file(rel: Path) -> bool:
    parts = {x.lower() for x in rel.parts[:-1]}
    name = rel.name.lower()
    return bool(parts & {"test", "tests", "__tests__", "spec", "e2e", "__mocks__"}) or bool(
        re.search(r"\.(test|spec)\.[cm]?[jt]sx?$", name)
    )


def report(findings: list[Finding], args, title: str, scanned: int) -> int:
    """Filter, print (text or JSON) and return the exit code."""
    min_rank = SEVERITIES.index(args.min_severity)
    shown = [
        f
        for f in findings
        if SEVERITIES.index(f.severity) >= min_rank and not any(f.rule.startswith(i) for i in args.ignore)
    ]
    seen = set()
    unique = []
    for f in shown:
        key = (f.rule, f.file, f.line)
        if key not in seen:
            seen.add(key)
            unique.append(f)
    shown = unique
    shown.sort(key=lambda f: (-SEVERITIES.index(f.severity), f.file, f.line, f.rule))
    counts = {s: sum(1 for f in shown if f.severity == s) for s in SEVERITIES}
    if args.json:
        print(
            json.dumps({"scanned_files": scanned, "findings": [asdict(f) for f in shown], "summary": counts}, indent=2)
        )
    else:
        print(f"{title}: {scanned} file(s) scanned")
        for f in shown:
            loc = f"{f.file}:{f.line}" if f.line else f.file
            print(f"  {f.severity.upper():6} {f.rule:28} {loc}")
            print(f"         {f.message}")
            if f.fix:
                print(f"         fix: {f.fix}")
        print("\n" + ", ".join(f"{counts[s]} {s}" for s in reversed(SEVERITIES)))
    if args.fail_on == "none":
        return 0
    rank = SEVERITIES.index(args.fail_on)
    return 1 if any(SEVERITIES.index(f.severity) >= rank for f in shown) else 0


def add_common_args(p: argparse.ArgumentParser, fail_on: str = "medium") -> None:
    p.add_argument("--json", action="store_true", help="print JSON")
    p.add_argument("--fail-on", default=fail_on, choices=[*SEVERITIES, "none"], help=f"default {fail_on}")
    p.add_argument("--min-severity", default="info", choices=SEVERITIES, help="hide findings below this")
    p.add_argument("--ignore", action="append", default=[], help="rule id or prefix to skip (repeatable)")
    p.add_argument("--exclude", action="append", default=[], help="extra directory name to skip (repeatable)")


SECRET_NAME_RE = re.compile(r"(SECRET|PASSWORD|PASSWD|TOKEN|API_?KEY|PRIVATE_?KEY|CREDENTIAL)", re.I)
HEALTH_RE = re.compile(
    r"""['"`]/(?:api/)?(?:health|healthz|healthcheck|livez|readyz|live|ready|status|ping)['"`/]|@nestjs/terminus|@godaddy/terminus"""
)
SHUTDOWN_LIBS_RE = re.compile(
    r"""['"](?:@godaddy/terminus|close-with-grace|http-terminator|stoppable|lightship|@nestjs/terminus)['"]|enableShutdownHooks\s*\("""
)


def dockerfile_instructions(text: str) -> list[tuple[int, str, str]]:
    """(line, INSTRUCTION, args) with continuations joined and comments dropped."""
    out = []
    buf, start = "", 0
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.rstrip()
        if not buf and (not line.strip() or line.lstrip().startswith("#")):
            continue
        if not buf:
            start = n
        if line.endswith("\\"):
            buf += line[:-1] + " "
            continue
        buf += line
        parts = buf.strip().split(None, 1)
        out.append((start, parts[0].upper(), parts[1] if len(parts) > 1 else ""))
        buf = ""
    return out


def check_dockerfile(path: Path, label: str) -> list[Finding]:
    out: list[Finding] = []
    ins = dockerfile_instructions(path.read_text(encoding="utf-8", errors="replace"))
    stages: list[list[tuple[int, str, str]]] = []
    for item in ins:
        if item[1] == "FROM":
            stages.append([])
        if stages:
            stages[-1].append(item)
    if not stages:
        return [Finding("docker.no_from", "medium", label, 0, "no FROM instruction", "")]
    for st in stages:
        line, _, args = st[0]
        image = [a for a in args.split() if not a.startswith("--")][0]
        if re.match(r"^(?:docker\.io/)?(?:library/)?node(?::(?:latest|current|current-\w+))?$", image):
            out.append(
                Finding(
                    "docker.base_latest",
                    "high",
                    label,
                    line,
                    f"FROM {image}: unpinned Node version",
                    "pin the LTS major and variant: node:22-bookworm-slim (or a digest)",
                )
            )
    final = stages[-1]
    fline, _, fargs = final[0]
    fimage = [a for a in fargs.split() if not a.startswith("--")][0]
    distroless_nonroot = "distroless" in fimage and "nonroot" in fimage
    if re.match(r"^(?:docker\.io/)?(?:library/)?node:\d+(?:\.\d+)*(?:-(?:bookworm|bullseye|trixie))?$", fimage):
        out.append(
            Finding(
                "docker.base_full",
                "info",
                label,
                fline,
                f"final image {fimage} is the full Debian image (~1 GB)",
                "use node:<major>-bookworm-slim, -alpine or gcr.io/distroless/nodejs<major>-debian12:nonroot",
            )
        )
    users = [(ln, a.strip()) for ln, i, a in final if i == "USER"]
    if not distroless_nonroot and (not users or users[-1][1].split(":")[0] in ("root", "0")):
        out.append(
            Finding(
                "docker.root",
                "high",
                label,
                fline,
                "final stage runs as root",
                "add 'USER node' (official images ship a node user) after copying files with --chown=node:node",
            )
        )
    runs = [(ln, a) for ln, i, a in final if i == "RUN"]
    all_runs = [(ln, a) for st in stages for ln, i, a in st if i == "RUN"]
    for ln, a in all_runs:
        if re.search(r"\bnpm\s+(?:install|i)\b(?!\s+-g)", a) and not re.search(r"\bnpm\s+(?:install|i)\s+-g\b", a):
            out.append(
                Finding(
                    "docker.npm_install",
                    "medium",
                    label,
                    ln,
                    "npm install in the image build (ignores the lockfile on mismatch)",
                    "RUN npm ci (with --omit=dev in the runtime stage)",
                )
            )
        if re.search(r"\byarn(?:\s+install)?\s*(?:$|&&)", a) and not re.search(r"--frozen-lockfile|--immutable", a):
            out.append(
                Finding(
                    "docker.npm_install",
                    "medium",
                    label,
                    ln,
                    "yarn install without --frozen-lockfile/--immutable",
                    "yarn install --immutable (berry) or --frozen-lockfile (v1)",
                )
            )
    installs = [
        (ln, a)
        for ln, a in runs
        if re.search(r"\b(?:npm\s+(?:ci|install|i)|yarn(?:\s+install)?|pnpm\s+(?:install|i))\b", a)
    ]
    prod_only = any(re.search(r"--omit[= ]dev|--only[= ]prod|--production|--prod\b|prune", a) for _, a in runs)
    if installs and not prod_only:
        out.append(
            Finding(
                "docker.dev_deps",
                "medium",
                label,
                installs[0][0],
                "final image installs devDependencies",
                "npm ci --omit=dev in the runtime stage (build in an earlier stage and COPY --from=build /app/dist)",
            )
        )
    envs = " ".join(a for _, i, a in final if i == "ENV")
    if not re.search(r"\bNODE_ENV[= ]+[\"']?production", envs):
        out.append(
            Finding(
                "docker.node_env",
                "low",
                label,
                fline,
                "NODE_ENV=production not set in the final stage",
                "ENV NODE_ENV=production (frameworks enable caching and skip dev behaviour)",
            )
        )
    cmds = [(ln, i, a) for ln, i, a in final if i in ("CMD", "ENTRYPOINT")]
    if cmds:
        ln, i, a = cmds[-1]
        if re.search(r"\b(?:npm|yarn|pnpm)\b[\s\",]+(?:run[\s\",]+)?start\b|\b(?:npm|yarn|pnpm)\"\s*,\s*\"run", a):
            out.append(
                Finding(
                    "docker.npm_start",
                    "medium",
                    label,
                    ln,
                    f"{i} runs the app through npm/yarn",
                    'CMD ["node", "dist/server.js"]: the package manager adds a process and can swallow SIGTERM',
                )
            )
        elif not a.strip().startswith("["):
            out.append(
                Finding(
                    "docker.shell_form",
                    "medium",
                    label,
                    ln,
                    f"{i} in shell form: /bin/sh is PID 1 and does not forward SIGTERM",
                    'use exec form: CMD ["node", "dist/server.js"]',
                )
            )
        if not re.search(r"tini|dumb-init", " ".join(a for _, _, a in final)):
            out.append(
                Finding(
                    "docker.no_init",
                    "info",
                    label,
                    ln,
                    "no init process (node runs as PID 1)",
                    "fine if the app handles SIGTERM and spawns no children; otherwise docker run --init or tini",
                )
            )
    else:
        out.append(
            Finding(
                "docker.no_cmd",
                "low",
                label,
                fline,
                "final stage has no CMD/ENTRYPOINT",
                'CMD ["node", "dist/server.js"]',
            )
        )
    for st in stages:
        copy_all = next(
            (
                ln
                for ln, i, a in st
                if i == "COPY" and re.search(r"(?:^|\s)\.\s+\.(?:/)?\s*$", a.split("--")[-1] if "--" in a else a)
            ),
            None,
        )
        inst = next(
            (ln for ln, i, a in st if i == "RUN" and re.search(r"\b(?:npm\s+(?:ci|install)|yarn|pnpm\s+install)\b", a)),
            None,
        )
        if copy_all and inst and copy_all < inst:
            out.append(
                Finding(
                    "docker.copy_before_install",
                    "low",
                    label,
                    copy_all,
                    "COPY . . before installing dependencies",
                    "COPY package*.json ./ then RUN npm ci, then COPY the rest (cache reuse)",
                )
            )
    for st in stages:
        for ln, i, a in st:
            if i in ("ENV", "ARG"):
                for m in re.finditer(r"([A-Za-z_][A-Za-z0-9_]*)\s*[= ]\s*(\"[^\"]+\"|'[^']+'|\S+)", a):
                    if SECRET_NAME_RE.search(m.group(1)) and m.group(2).strip("\"'") and not m.group(2).startswith("$"):
                        out.append(
                            Finding(
                                "docker.secret_env",
                                "high",
                                label,
                                ln,
                                f"{i} {m.group(1)} has a value baked into the image (hidden)",
                                "pass secrets at runtime (env/secret files) or with RUN --mount=type=secret; rotate it",
                            )
                        )
            if i == "ADD" and re.search(r"https?://", a):
                out.append(
                    Finding(
                        "docker.add_url",
                        "low",
                        label,
                        ln,
                        "ADD from a URL (no checksum)",
                        "ADD --checksum=sha256:... or RUN curl with verification",
                    )
                )
    if not any(i == "HEALTHCHECK" for _, i, _ in final):
        out.append(
            Finding(
                "docker.no_healthcheck",
                "info",
                label,
                fline,
                "no HEALTHCHECK",
                "fine on Kubernetes/ECS (they probe themselves); for plain Docker/Compose add one hitting /healthz",
            )
        )
    return out


def check_dockerignore(root: Path) -> list[Finding]:
    di = root / ".dockerignore"
    if not di.is_file():
        return [
            Finding(
                "dockerignore.missing",
                "medium",
                str(di),
                0,
                "no .dockerignore: node_modules, .env and .git go into the build context",
                "add .dockerignore (see assets/.dockerignore)",
            )
        ]
    lines = {
        ln.strip().rstrip("/").lstrip("/")
        for ln in di.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.startswith("#")
    }
    missing = [
        n
        for n, pats in (
            ("node_modules", {"node_modules", "**/node_modules"}),
            (".env", {".env", ".env*", "*.env", "**/.env"}),
            (".git", {".git", "**/.git"}),
        )
        if not lines & pats
    ]
    if missing:
        return [
            Finding(
                "dockerignore.incomplete",
                "medium",
                str(di),
                0,
                f".dockerignore does not exclude {', '.join(missing)}",
                "add them (secrets and host node_modules must never reach the image)",
            )
        ]
    return []


def check_pm2(path: Path, label: str) -> list[Finding]:
    text = strip_comments(path.read_text(encoding="utf-8", errors="replace"))
    out = []
    if re.search(r"\bwatch['\"]?\s*:\s*true", text):
        out.append(
            Finding(
                "pm2.watch",
                "medium",
                label,
                0,
                "watch: true restarts production on file changes",
                "watch only in development",
            )
        )
    if not re.search(r"kill_timeout", text):
        out.append(
            Finding(
                "pm2.no_kill_timeout",
                "low",
                label,
                0,
                "no kill_timeout: PM2 sends SIGKILL after 1.6 s",
                "kill_timeout: 10000 (longer than your graceful shutdown)",
            )
        )
    if re.search(r"exec_mode['\"]?\s*:\s*['\"]cluster", text) and not re.search(r"wait_ready", text):
        out.append(
            Finding(
                "pm2.no_wait_ready",
                "info",
                label,
                0,
                "cluster mode without wait_ready: reloads route traffic before the app is ready",
                "wait_ready: true + process.send('ready') after listen; listen_timeout",
            )
        )
    if re.search(r"script['\"]?\s*:\s*['\"](?:npm|yarn|pnpm)['\"]", text):
        out.append(
            Finding("pm2.npm_script", "low", label, 0, "PM2 runs npm instead of node", "script: 'dist/server.js'")
        )
    return out


def check_systemd(path: Path, label: str) -> list[Finding]:
    text = path.read_text(encoding="utf-8", errors="replace")
    keys: dict[str, list[tuple[int, str]]] = {}
    for n, raw in enumerate(text.splitlines(), 1):
        m = re.match(r"^\s*([A-Za-z]+)\s*=\s*(.*)$", raw)
        if m:
            keys.setdefault(m.group(1), []).append((n, m.group(2).strip()))
    if "ExecStart" not in keys:
        return []
    out = []
    user = keys.get("User", [(0, "")])[-1][1]
    if not user or user in ("root", "0"):
        if keys.get("DynamicUser", [(0, "")])[-1][1].lower() not in ("yes", "true"):
            out.append(
                Finding(
                    "systemd.root",
                    "high",
                    label,
                    0,
                    "service runs as root",
                    "User=nodeapp (system user) or DynamicUser=yes",
                )
            )
    if "Restart" not in keys:
        out.append(
            Finding(
                "systemd.no_restart",
                "medium",
                label,
                0,
                "no Restart=: a crash leaves the service down",
                "Restart=on-failure, RestartSec=2",
            )
        )
    for n, v in keys.get("Environment", []):
        for m in re.finditer(r"\"?([A-Za-z_][A-Za-z0-9_]*)=([^\s\"]+)", v):
            if SECRET_NAME_RE.search(m.group(1)):
                out.append(
                    Finding(
                        "systemd.secret_env",
                        "high",
                        label,
                        n,
                        f"{m.group(1)} set inline in the unit (readable via systemctl show)",
                        "EnvironmentFile=/etc/nodeapp/env (root:nodeapp 0640) or LoadCredential=",
                    )
                )
    exec_start = keys["ExecStart"][-1]
    if re.search(r"\b(?:npm|yarn|pnpm)\b", exec_start[1]):
        out.append(
            Finding(
                "systemd.npm_start",
                "low",
                label,
                exec_start[0],
                "ExecStart runs npm",
                "ExecStart=/usr/bin/node /srv/app/dist/server.js",
            )
        )
    if not keys.get("NoNewPrivileges") or not keys.get("ProtectSystem"):
        out.append(
            Finding(
                "systemd.hardening",
                "low",
                label,
                0,
                "missing sandboxing options",
                "NoNewPrivileges=yes, ProtectSystem=strict, ProtectHome=yes, PrivateTmp=yes, ReadWritePaths=...",
            )
        )
    return out


def check_source(sources: list[Source], containerised: bool) -> list[Finding]:
    out: list[Finding] = []
    code = "\n".join(s.code for s in sources)
    listens = [
        (s, m) for s in sources for m in re.finditer(r"\.listen\s*\(|NestFactory\.create|\bserve\s*\(\s*\{", s.code)
    ]
    if not listens:
        return out
    s, m = listens[0]
    line = s.line_of(m.start())
    has_lib = bool(SHUTDOWN_LIBS_RE.search(code))
    handlers = [
        (src, h) for src in sources for h in re.finditer(r"process\.(?:on|once)\s*\(\s*['\"]SIGTERM['\"]", src.code)
    ]
    if not handlers and not has_lib and not s.ignored(line, "app.no_sigterm"):
        out.append(
            Finding(
                "app.no_sigterm",
                "high",
                s.label,
                line,
                "no SIGTERM handling: deploys and restarts drop in-flight requests",
                "on SIGTERM: fail readiness, server.close(), close DB/Redis, exit (assets/lifecycle.mjs)",
            )
        )
    for src, h in handlers:
        args = call_args(src.code, src.code.index("(", h.start()))
        if not re.search(r"\.close\s*\(|shutdown|terminate|stop\s*\(|closeAll|gracefully", args, re.I):
            out.append(
                Finding(
                    "app.sigterm_no_close",
                    "medium",
                    src.label,
                    src.line_of(h.start()),
                    "SIGTERM handler exits without closing the server",
                    "await new Promise(r => server.close(r)) before exit",
                )
            )
    if not HEALTH_RE.search(code) and not s.ignored(line, "app.no_health"):
        out.append(
            Finding(
                "app.no_health",
                "medium",
                s.label,
                line,
                "no health endpoint (/healthz, /readyz)",
                "liveness /healthz (process up) and readiness /readyz (dependencies ok, not shutting down)",
            )
        )
    if containerised:
        for src, lm in listens:
            args = call_args(src.code, lm.end() - 1) if lm.group(0).startswith(".listen") else ""
            if re.search(r"""['"](?:localhost|127\.0\.0\.1)['"]""", args):
                out.append(
                    Finding(
                        "app.listen_localhost",
                        "medium",
                        src.label,
                        src.line_of(lm.start()),
                        "listens on localhost: unreachable from outside the container",
                        "listen on 0.0.0.0 (or HOST env defaulting to 0.0.0.0)",
                    )
                )
            elif re.search(r"[Ff]astify\s*\(", src.code) and args.strip().startswith("{") and "host" not in args:
                out.append(
                    Finding(
                        "app.listen_localhost",
                        "medium",
                        src.label,
                        src.line_of(lm.start()),
                        "Fastify listen() without host binds to localhost only",
                        "app.listen({ port, host: '0.0.0.0' })",
                    )
                )
    return out


def scan(root: Path, excludes: set[str] | None = None) -> tuple[list[Finding], int]:
    findings: list[Finding] = []
    skip = DEFAULT_EXCLUDES | (excludes or set())
    files = [
        f for f in sorted(root.rglob("*")) if f.is_file() and not any(p in skip for p in f.relative_to(root).parts[:-1])
    ]
    dockerfiles = [
        f for f in files if f.name == "Dockerfile" or f.name.startswith("Dockerfile.") or f.name.endswith(".Dockerfile")
    ]
    for f in dockerfiles:
        findings += check_dockerfile(f, str(f))
    if dockerfiles:
        findings += check_dockerignore(root)
    for f in files:
        if re.match(r"^ecosystem\.config\.(?:c?js|mjs|json)$|^pm2\.(?:json|ya?ml)$", f.name):
            findings += check_pm2(f, str(f))
        elif f.suffix == ".service":
            findings += check_systemd(f, str(f))
    sources = iter_sources([str(root)], skip, include_tests=False)
    sources = [s for s in sources if not s.path.name.startswith("ecosystem.config")]
    findings += check_source(sources, containerised=bool(dockerfiles))
    return findings, len(files)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="Check Dockerfile, .dockerignore, PM2, systemd and lifecycle code of a Node.js service (read-only).",
        epilog="Exit codes: 0 = clean, 1 = findings at or above --fail-on, 2 = error.",
    )
    p.add_argument("root", nargs="?", default=".", help="project folder (default .)")
    add_common_args(p)
    args = p.parse_args(argv)
    root = Path(args.root)
    if not root.is_dir():
        print(f"error: {root} is not a directory", file=sys.stderr)
        return 2
    findings, n = scan(root, set(args.exclude))
    return report(findings, args, "deploy check", n)


if __name__ == "__main__":
    sys.exit(main())
