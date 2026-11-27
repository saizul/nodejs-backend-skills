#!/usr/bin/env python3
"""Check Node.js JS/TS source for error-handling mistakes.

Rules:
  catch.empty                 empty catch blocks and .catch(() => {}) that swallow errors
  throw.literal               throw 'string' / throw {...} (no stack trace, breaks instanceof)
  promise.async_executor      new Promise(async ...) loses rejections
  express.async_unhandled     Express 4 async route without try/catch or wrapper (request hangs)
  express.no_error_handler    Express app without a 4-argument error middleware
  error.raw_to_client         5xx responses that send err.message or the raw error object
  process.handler_no_exit     uncaughtException handler that keeps the process running
  process.no_rejection_handler / process.no_exception_handler   no last-resort logging
  fastify.no_error_handler    Fastify app without setErrorHandler (info)

Express major version is read from the nearest package.json (or --express-major).
Suppress a line with a "nodeskills-ignore" comment. Exit codes: 0 ok, 1 findings, 2 error.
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


ROUTE_RE = re.compile(
    r"\b(?:app|router|api|server|\w+Router|\w+Routes)\.(?:get|post|put|patch|delete|all|use|options|head)\s*\("
)
ASYNC_RE = re.compile(r"\basync\s*(?:function\b|\(|[A-Za-z_$][\w$]*\s*=>)")
WRAPPER_RE = re.compile(r"\b(?:asyncHandler|catchAsync|asyncWrap|wrapAsync|wrap|tryCatch|handleAsync|ah)\s*\(\s*async")
ERR_MW_RE = re.compile(
    r"\(\s*(?:err|error|e)\w*\s*(?::\s*[\w.<>|\[\] ]+)?\s*,\s*_?req\w*\s*(?::\s*[\w.<>]+)?\s*,\s*_?res\w*\s*(?::\s*[\w.<>]+)?\s*,\s*_?next"
)


def express_major(paths: list[str]) -> int | None:
    for raw in paths:
        p = Path(raw).resolve()
        for d in [p, *p.parents] if p.is_dir() else [p.parent, *p.parent.parents]:
            pj = d / "package.json"
            if pj.is_file():
                try:
                    deps = json.loads(pj.read_text(encoding="utf-8")).get("dependencies") or {}
                except (OSError, json.JSONDecodeError):
                    break
                spec = str(deps.get("express", ""))
                m = re.search(r"(\d+)", spec)
                return int(m.group(1)) if m else None
    return None


def _f(src: Source, idx: int, rule: str, severity: str, message: str, fix: str) -> Finding | None:
    line = src.line_of(idx)
    return None if src.ignored(line, rule) else Finding(rule, severity, src.label, line, message, fix)


def scan_source(src: Source, major: int | None, wrapped_globally: bool) -> list[Finding]:
    code, bare = src.code, src.bare
    out: list[Finding | None] = []
    add = out.append
    for m in re.finditer(r"\bcatch\s*(?:\(\s*[^)]*\))?\s*\{\s*\}", bare):
        add(
            _f(
                src,
                m.start(),
                "catch.empty",
                "medium",
                "empty catch block swallows the error",
                "handle it, rethrow, or log with context; if intentional, add a comment saying why",
            )
        )
    for m in re.finditer(
        r"\.catch\s*\(\s*(?:\(\s*\w*\s*\)|\w+)\s*=>\s*(?:\{\s*\}|undefined|null|void 0)\s*\)|\.catch\s*\(\s*(?:noop|_\.noop)\s*\)",
        bare,
    ):
        add(
            _f(
                src,
                m.start(),
                "catch.empty",
                "medium",
                ".catch() that discards the error",
                "log it (logger.warn({ err }, '...')) or let it propagate",
            )
        )
    for m in re.finditer(r"\bthrow\s+(?:['\"`]|\{)", code):
        add(
            _f(
                src,
                m.start(),
                "throw.literal",
                "low",
                "throwing a non-Error value (no stack trace)",
                "throw new Error('...', { cause }) or a custom subclass (class NotFoundError extends Error)",
            )
        )
    for m in re.finditer(r"\bnew\s+Promise\s*\(\s*async\b", bare):
        add(
            _f(
                src,
                m.start(),
                "promise.async_executor",
                "medium",
                "async Promise executor: thrown errors never reject the promise",
                "drop the wrapper and use async/await directly, or keep the executor synchronous",
            )
        )

    if major is not None and major < 5 and not wrapped_globally:
        for m in ROUTE_RE.finditer(bare):
            args = call_args(code, m.end() - 1)
            am = ASYNC_RE.search(args)
            if not am or WRAPPER_RE.search(args):
                continue
            body = args[am.start() :]
            if re.search(r"\btry\s*\{", body):
                continue
            add(
                _f(
                    src,
                    m.start(),
                    "express.async_unhandled",
                    "high",
                    "async route handler in Express 4: a rejected promise is not passed to next(), the request hangs "
                    "and the rejection may crash the process",
                    "upgrade to Express 5, wrap handlers (asyncHandler), or try/catch and call next(err)",
                )
            )

    for m in re.finditer(r"\.status\s*\(\s*5\d\d\s*\)\s*\.\s*(?:json|send)\s*\(", bare):
        args = call_args(code, m.end() - 1, limit=400)
        if re.search(r"\b(?:err|error|e|ex)\.message\b", args) or re.fullmatch(r"\s*(?:err|error|e|ex)\s*", args):
            add(
                _f(
                    src,
                    m.start(),
                    "error.raw_to_client",
                    "low",
                    "5xx response exposes the internal error message",
                    "send a generic problem+json body with a request id; log the error server-side",
                )
            )

    for m in re.finditer(r"\bprocess\.on\s*\(\s*['\"]uncaughtException['\"]", code):
        args = call_args(code, code.index("(", m.start()))
        if not re.search(r"process\.exit|exitCode|shutdown|\bthrow\b|abort\(", args):
            add(
                _f(
                    src,
                    m.start(),
                    "process.handler_no_exit",
                    "medium",
                    "uncaughtException handler keeps the process running in an unknown state",
                    "log, start graceful shutdown, then process.exit(1); let the supervisor restart it",
                )
            )
    return [f for f in out if f]


def project_checks(sources: list[Source], major: int | None) -> list[Finding]:
    out = []
    code = "\n".join(s.code for s in sources)
    servers = [
        (s, m) for s in sources for m in re.finditer(r"\.listen\s*\(|NestFactory\.create|\bserve\s*\(\s*\{", s.code)
    ]
    if servers:
        s, m = servers[0]
        line = s.line_of(m.start())
        if not re.search(r"process\.on\s*\(\s*['\"]unhandledRejection['\"]", code) and not s.ignored(line, "process"):
            out.append(
                Finding(
                    "process.no_rejection_handler",
                    "low",
                    s.label,
                    line,
                    "no process.on('unhandledRejection') - since Node 15 the process crashes without your logger seeing it",
                    "log with the structured logger, then shut down gracefully and exit(1)",
                )
            )
        if not re.search(r"process\.on\s*\(\s*['\"]uncaughtException['\"]", code) and not s.ignored(line, "process"):
            out.append(
                Finding(
                    "process.no_exception_handler",
                    "low",
                    s.label,
                    line,
                    "no process.on('uncaughtException') last-resort logger",
                    "log fatal with the error, flush logs, exit(1)",
                )
            )
    express_apps = [(s, m) for s in sources for m in re.finditer(r"(?<![\w.$])express\s*\(\s*\)", s.code)]
    if express_apps and not any(ERR_MW_RE.search(s.code) for s in sources):
        s, m = express_apps[0]
        line = s.line_of(m.start())
        if not s.ignored(line, "express.no_error_handler"):
            out.append(
                Finding(
                    "express.no_error_handler",
                    "medium",
                    s.label,
                    line,
                    "Express app without an error middleware (err, req, res, next): default handler sends HTML",
                    "add a final app.use((err, req, res, next) => ...) that logs and sends problem+json",
                )
            )
    fastify_apps = [(s, m) for s in sources for m in re.finditer(r"(?<![\w.$])[Ff]astify\s*\(\s*[{)]", s.code)]
    if fastify_apps and "setErrorHandler" not in code:
        s, m = fastify_apps[0]
        out.append(
            Finding(
                "fastify.no_error_handler",
                "info",
                s.label,
                s.line_of(m.start()),
                "Fastify app uses the default error handler",
                "app.setErrorHandler to map domain errors to status codes and problem+json",
            )
        )
    return out


def scan(paths: list[str], excludes: set[str] | None = None, major: int | None = None) -> tuple[list[Finding], int]:
    sources = iter_sources(paths, DEFAULT_EXCLUDES | (excludes or set()), include_tests=False)
    if major is None:
        major = express_major(paths)
    all_code = "\n".join(s.code for s in sources)
    wrapped = bool(re.search(r"['\"](?:express-async-errors|@root/async-router|express-promise-router)['\"]", all_code))
    findings: list[Finding] = []
    for s in sources:
        findings += scan_source(s, major, wrapped)
    findings += project_checks(sources, major)
    return findings, len(sources)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="Find error-handling mistakes in Node.js JS/TS source (read-only).",
        epilog="Exit codes: 0 = clean, 1 = findings at or above --fail-on, 2 = error.",
    )
    p.add_argument("paths", nargs="+", help="files or directories")
    p.add_argument("--express-major", type=int, help="Express major version (default: from package.json)")
    add_common_args(p)
    args = p.parse_args(argv)
    try:
        findings, n = scan(args.paths, set(args.exclude), args.express_major)
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return report(findings, args, "error handling check", n)


if __name__ == "__main__":
    sys.exit(main())
