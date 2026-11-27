#!/usr/bin/env python3
"""Check BullMQ (and legacy Bull) usage in Node.js JS/TS source.

Rules:
  bullmq.no_connection          Queue/Worker/QueueEvents/FlowProducer without an explicit connection
  bullmq.worker_redis_retries   ioredis connection for a Worker without maxRetriesPerRequest: null
  bullmq.no_error_listener      Worker without .on('error') (unhandled 'error' events crash Node)
  bullmq.no_close               Worker never closed (no graceful shutdown; jobs stall on deploy)
  bullmq.no_attempts            jobs added without attempts and no defaultJobOptions.attempts
  bullmq.attempts_no_backoff    retries configured without backoff
  bullmq.no_retention           no removeOnComplete/removeOnFail (Redis memory grows forever)
  bullmq.no_failed_listener     no 'failed' handling/alerting
  bullmq.large_payload          whole request bodies / buffers stored in job data
  bullmq.no_job_id              add() without jobId/deduplication (info; duplicates on retry)
  bullmq.repeat_legacy          repeat option in add(): prefer upsertJobScheduler (info)
  bullmq.queue_scheduler        QueueScheduler is obsolete since BullMQ 2 (info)
  bull.legacy                   legacy "bull" package (info)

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


CTOR_RE = re.compile(r"\bnew\s+(Queue|Worker|QueueEvents|FlowProducer)\s*(?:<[^>]*>)?\s*\(")
REDIS_RE = re.compile(r"\bnew\s+(?:IORedis|Redis|IORedis\.default)\s*\(")
ADD_RE = re.compile(r"\.(add|addBulk)\s*\(")
BULLMQ_IMPORT_RE = re.compile(r"""['"](?:bullmq|@nestjs/bullmq)['"]""")


def _f(src: Source, idx: int, rule: str, severity: str, message: str, fix: str) -> Finding | None:
    line = src.line_of(idx)
    return None if src.ignored(line, rule) else Finding(rule, severity, src.label, line, message, fix)


def scan(paths: list[str], excludes: set[str] | None = None) -> tuple[list[Finding], int]:
    sources = iter_sources(paths, DEFAULT_EXCLUDES | (excludes or set()), include_tests=False)
    bull_sources = [s for s in sources if BULLMQ_IMPORT_RE.search(s.code) or re.search(r"""['"]bull['"]""", s.code)]
    all_code = "\n".join(s.code for s in bull_sources)
    out: list[Finding | None] = []
    add = out.append
    default_attempts = bool(re.search(r"defaultJobOptions\s*:\s*\{[^}]*\battempts\s*:", all_code, re.S)) or bool(
        re.search(r"BullModule\.(?:forRoot|registerQueue)[\s\S]{0,400}\battempts\s*:", all_code)
    )
    retention_anywhere = bool(re.search(r"\bremoveOn(?:Complete|Fail)\s*:", all_code))
    workers = []

    for s in bull_sources:
        code = s.code
        if re.search(r"""(?:require\s*\(\s*|from\s+)['"]bull['"]""", code):
            m = re.search(r"""['"]bull['"]""", code)
            add(
                _f(
                    s,
                    m.start(),
                    "bull.legacy",
                    "info",
                    "legacy 'bull' package (maintenance mode)",
                    "new code: bullmq (TypeScript, flows, job schedulers); migrate queue by queue",
                )
            )
        for m in re.finditer(r"\bnew\s+QueueScheduler\b", code):
            add(
                _f(
                    s,
                    m.start(),
                    "bullmq.queue_scheduler",
                    "info",
                    "QueueScheduler is not needed since BullMQ 2.0",
                    "remove it; delayed jobs and stalled checks run inside workers",
                )
            )
        for m in CTOR_RE.finditer(code):
            kind = m.group(1)
            args = call_args(code, m.end() - 1)
            if "connection" not in args and not re.search(r"BullModule|@Processor|forRoot", code):
                add(
                    _f(
                        s,
                        m.start(),
                        "bullmq.no_connection",
                        "medium",
                        f"new {kind}() without connection: defaults to localhost:6379",
                        "pass { connection } built from REDIS_URL (one shared ioredis instance for Queues, its own for each Worker)",
                    )
                )
            if kind == "Worker":
                workers.append((s, m))
                cm = re.search(r"\bconcurrency\s*:\s*(\d+)", args)
                if cm and int(cm.group(1)) > 100:
                    add(
                        _f(
                            s,
                            m.start(),
                            "bullmq.high_concurrency",
                            "info",
                            f"concurrency {cm.group(1)} per worker",
                            "high concurrency only helps I/O-bound jobs; check DB/API pool sizes and rate limits",
                        )
                    )
        worker_args = [call_args(code, w.end() - 1) for w in CTOR_RE.finditer(code) if w.group(1) == "Worker"]
        if worker_args or re.search(r"@Processor\s*\(", code):
            for m in REDIS_RE.finditer(code):
                args = call_args(code, m.end() - 1)
                prefix = code[max(0, m.start() - 80) : m.start()]
                assigned = re.search(r"(?:const|let|var)\s+([\w$]+)\s*=\s*(?:\(\s*\)\s*=>\s*)?$", prefix)
                if assigned and worker_args:
                    name = assigned.group(1)
                    used_by_worker = any(
                        re.search(rf"\bconnection\s*:\s*{re.escape(name)}\b", wa)
                        or (name == "connection" and re.search(r"(?<![\w$])connection\s*[,}]", wa))
                        for wa in worker_args
                    )
                    if not used_by_worker:
                        continue
                if not re.search(r"maxRetriesPerRequest\s*:\s*null", args):
                    add(
                        _f(
                            s,
                            m.start(),
                            "bullmq.worker_redis_retries",
                            "medium",
                            "ioredis connection used by a Worker without maxRetriesPerRequest: null",
                            "new IORedis(process.env.REDIS_URL, { maxRetriesPerRequest: null }) - BullMQ workers require it",
                        )
                    )
        for m in ADD_RE.finditer(code):
            prefix = code[max(0, m.start() - 40) : m.start()]
            if not re.search(r"(?:queue|Queue|q|this\.\w*[Qq]ueue|\w+Queue)\s*$", prefix):
                continue
            args = call_args(code, m.end() - 1)
            if m.group(1) == "add":
                if "attempts" not in args and not default_attempts:
                    add(
                        _f(
                            s,
                            m.start(),
                            "bullmq.no_attempts",
                            "low",
                            "job added without attempts: a failure is final",
                            "attempts: 5, backoff: { type: 'exponential', delay: 1000 } (here or in defaultJobOptions)",
                        )
                    )
                if not re.search(r"\b(?:jobId|deduplication)\s*:", args):
                    add(
                        _f(
                            s,
                            m.start(),
                            "bullmq.no_job_id",
                            "info",
                            "job added without jobId/deduplication",
                            "use a deterministic jobId (e.g. `order-${orderId}-email`) so retried requests do not enqueue twice",
                        )
                    )
                if re.search(r"\brepeat\s*:", args):
                    add(
                        _f(
                            s,
                            m.start(),
                            "bullmq.repeat_legacy",
                            "info",
                            "repeatable job via add({ repeat })",
                            "BullMQ 5.16+: queue.upsertJobScheduler(id, { pattern }, { name, data }) is idempotent across deploys",
                        )
                    )
            if re.search(r"\b(?:req|request)\.body\b|\bBuffer\.|\.buffer\b|readFileSync", args):
                add(
                    _f(
                        s,
                        m.start(),
                        "bullmq.large_payload",
                        "low",
                        "request body or file contents stored in job data",
                        "store ids/references; load fresh data in the worker (smaller Redis, no stale data, no PII in Redis)",
                    )
                )
            if (
                "attempts" in args
                and "backoff" not in args
                and not re.search(r"defaultJobOptions[\s\S]{0,300}backoff", all_code)
            ):
                add(
                    _f(
                        s,
                        m.start(),
                        "bullmq.attempts_no_backoff",
                        "low",
                        "attempts without backoff: retries fire immediately",
                        "backoff: { type: 'exponential', delay: 1000 } (add jitter for thundering herds)",
                    )
                )
        for m in re.finditer(r"defaultJobOptions\s*:\s*\{", code):
            args = call_args(code, code.index("{", m.start()))
            if "attempts" in args and "backoff" not in args:
                add(
                    _f(
                        s,
                        m.start(),
                        "bullmq.attempts_no_backoff",
                        "low",
                        "defaultJobOptions.attempts without backoff",
                        "backoff: { type: 'exponential', delay: 1000 }",
                    )
                )

    queues = [(s, m) for s in bull_sources for m in CTOR_RE.finditer(s.code) if m.group(1) == "Queue"]
    if queues and not retention_anywhere:
        s, m = queues[0]
        add(
            _f(
                s,
                m.start(),
                "bullmq.no_retention",
                "low",
                "no removeOnComplete/removeOnFail: finished jobs stay in Redis forever",
                "defaultJobOptions: { removeOnComplete: { age: 86400, count: 1000 }, removeOnFail: { age: 7 * 86400 } }",
            )
        )
    if workers:
        s, m = workers[0]
        if not re.search(r"\.on\s*\(\s*['\"]error['\"]", all_code):
            add(
                _f(
                    s,
                    m.start(),
                    "bullmq.no_error_listener",
                    "medium",
                    "Worker without an 'error' listener",
                    "worker.on('error', (err) => logger.error({ err }, 'worker error'))",
                )
            )
        if not re.search(r"\.on\s*\(\s*['\"]failed['\"]|@OnWorkerEvent\s*\(\s*['\"]failed['\"]|QueueEvents", all_code):
            add(
                _f(
                    s,
                    m.start(),
                    "bullmq.no_failed_listener",
                    "low",
                    "failed jobs are not logged or alerted",
                    "worker.on('failed', (job, err) => logger.error({ err, jobId: job?.id }, 'job failed')) and alert on final failure",
                )
            )
        if not re.search(r"\.close\s*\(", all_code):
            add(
                _f(
                    s,
                    m.start(),
                    "bullmq.no_close",
                    "medium",
                    "Worker is never closed: on deploy, active jobs are cut off and stall",
                    "on SIGTERM: await worker.close() (waits for active jobs), then close queues and Redis",
                )
            )
    return [f for f in out if f], len(sources)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="Check BullMQ queue/worker code for reliability problems (read-only).",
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
    return report(findings, args, "bullmq check", n)


if __name__ == "__main__":
    sys.exit(main())
