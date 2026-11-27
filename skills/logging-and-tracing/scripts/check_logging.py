#!/usr/bin/env python3
"""Check Node.js JS/TS source for logging and tracing problems.

Rules:
  log.sensitive           passwords, tokens, cookies, authorization headers or req.body in log calls
  log.pino_error_dropped  logger.error('msg', err) - pino ignores the extra argument
  log.error_message_only  logging err.message / String(err): stack and cause are lost
  log.console             console.* in server code (unstructured, no levels/redaction)
  log.interpolated        logger.info(`... ${x}`) instead of fields (info)
  log.level_hardcoded     level: 'debug'/'trace' literal instead of LOG_LEVEL
  log.pretty_in_prod      pino-pretty transport without an environment guard
  pino.no_redact          pino used but no redact paths configured anywhere
  request_id.missing      HTTP server without request ids
  otel.late_init          OpenTelemetry NodeSDK started in a file that also imports what it instruments
  otel.no_shutdown        NodeSDK without sdk.shutdown() (spans lost on exit)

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


LOG_CALL_RE = re.compile(
    r"\b(?P<obj>logger|log|console|req\.log|request\.log|this\.logger|this\.log|fastify\.log|app\.log|server\.log|ctx\.log|c\.var\.logger)"
    r"\.(?P<lvl>trace|debug|info|warn|error|fatal|log)\s*\("
)
SENSITIVE_RE = re.compile(
    r"\b(password|passwd|pwd|secret|token|accessToken|refreshToken|idToken|apiKey|api_key|authorization|"
    r"cookie|cookies|creditCard|cardNumber|cvv|ssn|privateKey)\b",
    re.I,
)
FRAMEWORK_IMPORT_RE = re.compile(
    r"""(?:require\s*\(\s*|from\s+|import\s+)['"](?:express|fastify|@nestjs/core|hono|koa|pg|mysql2|ioredis|mongodb|"""
    r"""mongoose|node:http|http|undici|\./app|\./server|\.\./app)['"]"""
)


def _f(src: Source, idx: int, rule: str, severity: str, message: str, fix: str) -> Finding | None:
    line = src.line_of(idx)
    return None if src.ignored(line, rule) else Finding(rule, severity, src.label, line, message, fix)


def scan_source(src: Source, uses_pino: bool) -> list[Finding]:
    code, bare = src.code, src.bare
    out: list[Finding | None] = []
    add = out.append
    console_hits = []
    for m in LOG_CALL_RE.finditer(code):
        open_idx = m.end() - 1
        args_bare = call_args(bare, open_idx)
        args = call_args(code, open_idx)
        obj, lvl = m.group("obj"), m.group("lvl")
        if obj == "console":
            console_hits.append(m.start())
        sens = SENSITIVE_RE.search(args_bare)
        header = re.search(
            r"""headers\s*\[\s*['"`](authorization|cookie|x-api-key|proxy-authorization)['"`]""", args, re.I
        )
        whole = re.search(r"\b(?:req|request)\.headers\b(?!\s*[.\[])", args)
        if sens or header or whole:
            what = sens.group(1) if sens else header.group(1) if header else "req.headers"
            add(
                _f(
                    src,
                    m.start(),
                    "log.sensitive",
                    "high",
                    f"log call includes '{what}'",
                    "log ids, not credentials; configure redact paths (pino redact) for anything that might slip in",
                )
            )
        elif re.search(r"\b(?:req|request|ctx\.request)\.body\b", args_bare):
            add(
                _f(
                    src,
                    m.start(),
                    "log.sensitive",
                    "medium",
                    "log call includes the whole request body (passwords, PII)",
                    "log selected fields, or redact: ['req.body.password', ...]",
                )
            )
        if obj != "console" and uses_pino and lvl in ("error", "warn", "fatal", "info"):
            if re.match(r"""\s*(["'`])(?:(?!\1).)*\1\s*,\s*(?:err|error|e|ex|exception)\s*$""", args, re.S):
                add(
                    _f(
                        src,
                        m.start(),
                        "log.pino_error_dropped",
                        "medium",
                        "pino ignores extra arguments without %s placeholders: the error is not logged",
                        "logger.error({ err }, 'message') - error object first, message second",
                    )
                )
        if lvl in ("error", "fatal", "warn") and re.match(
            r"""\s*(?:(?:err|error|e|ex)\.message\b|String\(\s*(?:err|error|e)\s*\)|`[^`]*\$\{\s*(?:err|error|e)(?:\.message)?\s*\}[^`]*`\s*$)""",
            args,
        ):
            add(
                _f(
                    src,
                    m.start(),
                    "log.error_message_only",
                    "low",
                    "only the error message is logged (no stack, no cause)",
                    "pass the error object: logger.error({ err }, 'what failed')",
                )
            )
        if obj != "console" and lvl != "log" and re.match(r"\s*`[^`]*\$\{", args):
            add(
                _f(
                    src,
                    m.start(),
                    "log.interpolated",
                    "info",
                    "values interpolated into the message instead of fields",
                    "logger.info({ orderId, userId }, 'order created') - searchable and redactable",
                )
            )
    if console_hits:
        add(
            _f(
                src,
                console_hits[0],
                "log.console",
                "low",
                f"{len(console_hits)} console.* call(s) in server code",
                "use the app logger (pino) so output is JSON with levels, request ids and redaction",
            )
        )
    for m in re.finditer(r"""\blevel\s*:\s*['"](?:debug|trace)['"]""", code):
        add(
            _f(
                src,
                m.start(),
                "log.level_hardcoded",
                "low",
                "log level hard-coded to debug/trace",
                "level: process.env.LOG_LEVEL ?? 'info'",
            )
        )
    if "pino-pretty" in code and not re.search(
        r"NODE_ENV|isDev|isProd|development|production|process\.stdout\.isTTY", code
    ):
        idx = code.index("pino-pretty")
        add(
            _f(
                src,
                idx,
                "log.pretty_in_prod",
                "low",
                "pino-pretty transport without an environment check",
                "enable it only when NODE_ENV === 'development'; production logs must stay JSON",
            )
        )
    if re.search(r"\bnew\s+NodeSDK\s*\(", code):
        idx = re.search(r"\bnew\s+NodeSDK\s*\(", code).start()
        if FRAMEWORK_IMPORT_RE.search(code):
            add(
                _f(
                    src,
                    idx,
                    "otel.late_init",
                    "medium",
                    "NodeSDK is created in a file that also imports the app/framework/drivers: auto-instrumentation "
                    "may load too late to patch them",
                    "put the SDK in instrumentation.(m)js and start node with --import ./instrumentation.mjs "
                    "(ESM) or --require ./instrumentation.js (CJS)",
                )
            )
        if not re.search(r"\.shutdown\s*\(", code):
            add(
                _f(
                    src,
                    idx,
                    "otel.no_shutdown",
                    "low",
                    "NodeSDK without shutdown(): buffered spans are lost on exit",
                    "process.on('SIGTERM', () => sdk.shutdown().finally(() => process.exit(0)))",
                )
            )
    return [f for f in out if f]


def project_checks(sources: list[Source], uses_pino: bool) -> list[Finding]:
    out = []
    code = "\n".join(s.code for s in sources)
    if uses_pino and "redact" not in code:
        s = next(
            (s for s in sources if re.search(r"""['"](?:pino|pino-http)['"]|\blogger\s*:\s*[{t]""", s.code)), sources[0]
        )
        out.append(
            Finding(
                "pino.no_redact",
                "medium",
                s.label,
                0,
                "pino is used without redact paths",
                "redact: { paths: ['req.headers.authorization', 'req.headers.cookie', '*.password', '*.token'], "
                "censor: '[redacted]' }",
            )
        )
    servers = [
        (s, m) for s in sources for m in re.finditer(r"\.listen\s*\(|NestFactory\.create|\bserve\s*\(\s*\{", s.code)
    ]
    if servers and not re.search(
        r"genReqId|requestIdHeader|x-request-id|requestId\s*\(|hono/request-id|AsyncLocalStorage|cls-rtracer|nestjs-cls|correlation",
        code,
        re.I,
    ):
        s, m = servers[0]
        line = s.line_of(m.start())
        if not s.ignored(line, "request_id.missing"):
            out.append(
                Finding(
                    "request_id.missing",
                    "low",
                    s.label,
                    line,
                    "no request id generation or propagation found",
                    "pino-http genReqId (reuse x-request-id), Fastify requestIdHeader, hono/request-id; return it "
                    "in the response header and problem+json bodies",
                )
            )
    return out


def scan(paths: list[str], excludes: set[str] | None = None) -> tuple[list[Finding], int]:
    sources = iter_sources(paths, DEFAULT_EXCLUDES | (excludes or set()), include_tests=False)
    if not sources:
        return [], 0
    all_code = "\n".join(s.code for s in sources)
    uses_pino = bool(
        re.search(
            r"""['"](?:pino|pino-http|nestjs-pino|hono-pino)['"]|[Ff]astify\s*\(\s*\{[^)]*\blogger\s*:""", all_code
        )
    )
    findings: list[Finding] = []
    for s in sources:
        findings += scan_source(s, uses_pino)
    findings += project_checks(sources, uses_pino)
    return findings, len(sources)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="Find logging and tracing problems in Node.js JS/TS source (read-only).",
        epilog="Exit codes: 0 = clean, 1 = findings at or above --fail-on, 2 = error.",
    )
    p.add_argument("paths", nargs="+", help="files or directories (tests are skipped)")
    add_common_args(p)
    args = p.parse_args(argv)
    try:
        findings, n = scan(args.paths, set(args.exclude))
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return report(findings, args, "logging check", n)


if __name__ == "__main__":
    sys.exit(main())
