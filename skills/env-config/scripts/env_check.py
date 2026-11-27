#!/usr/bin/env python3
"""Compare .env.example with the environment variables a Node.js codebase reads.

Finds process.env.X, process.env["X"], const { X } = process.env, import.meta.env.X,
Bun.env.X, Deno.env.get("X"), configService.get("X"), keys of zod/envalid schemas that
parse process.env, and env("X") in schema.prisma.

Rules:
  env.undocumented        read in code, missing from .env.example
  env.unused              in .env.example, never read (library-read prefixes are info)
  env.example_secret      .env.example holds a real-looking secret (value never printed)
  env.default_secret      process.env.SECRET || 'literal' fallback
  env.missing_in_env      with --env: documented/used variable missing from .env
  env.extra_in_env        with --env: variable in .env but not in the example (info)
  env.file_not_ignored    .env exists and .gitignore does not ignore it
  env.example_ignored     .env.example is ignored by .gitignore
  env.no_validation       no schema validation of process.env found
  env.scattered           process.env read in many files (info)
  env.duplicate_key / env.name_format

Exit codes: 0 = nothing at or above --fail-on, 1 = findings, 2 = error.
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


import fnmatch  # noqa: E402

USAGE_PATTERNS = [
    re.compile(r"\bprocess\.env\??\.([A-Za-z_][A-Za-z0-9_]*)"),
    re.compile(r"""\bprocess\.env\??\.?\[\s*['"`]([A-Za-z_][A-Za-z0-9_]*)['"`]\s*\]"""),
    re.compile(r"\bimport\.meta\.env\.([A-Za-z_][A-Za-z0-9_]*)"),
    re.compile(r"\bBun\.env\.([A-Za-z_][A-Za-z0-9_]*)"),
    re.compile(r"""\bDeno\.env\.get\(\s*['"]([A-Za-z_][A-Za-z0-9_]*)['"]"""),
    re.compile(
        r"""\b(?:configService|config|this\.config|this\.configService)\.(?:get|getOrThrow)\s*(?:<[^>]*>)?\(\s*['"]([A-Z][A-Z0-9_]*)['"]"""
    ),
]
DESTRUCTURE_RE = re.compile(r"\{([^{}]*)\}\s*=\s*process\.env\b")
SCHEMA_PARSE_RE = re.compile(
    r"(?:\.(?:safeParse|parse)\s*\(\s*process\.env\b|cleanEnv\s*\(\s*process\.env|envSchema\s*\(|createEnv\s*\()"
)
SCHEMA_KEY_RE = re.compile(r"^\s*([A-Z][A-Z0-9_]*)\s*:", re.M)
PRISMA_ENV_RE = re.compile(r"""env\(\s*["']([A-Za-z_][A-Za-z0-9_]*)["']\s*\)""")
RUNTIME_VARS = {"NODE_ENV", "CI", "HOME", "PATH", "PWD", "HOSTNAME", "TERM", "USER", "SHELL", "TMPDIR", "LANG", "TZ"}
LIBRARY_PREFIXES = (
    "OTEL_",
    "NODE_OPTIONS",
    "NODE_EXTRA_CA_CERTS",
    "UV_THREADPOOL_SIZE",
    "DEBUG",
    "PG",
    "AWS_",
    "npm_",
    "FORCE_COLOR",
    "NO_COLOR",
    "GOOGLE_APPLICATION_CREDENTIALS",
)
SECRET_NAME_RE = re.compile(r"(SECRET|PASSWORD|PASSWD|TOKEN|API_?KEY|PRIVATE_?KEY|CREDENTIALS?|DSN|_KEY$)", re.I)
PLACEHOLDER_RE = re.compile(
    r"^(?:|changeme|change[-_]me.*|replace[-_]?me.*|your[-_].*|<.*>|\$\{.*\}|x{3,}|\*{3,}|todo|dummy.*|example.*|"
    r"placeholder.*|secret|password|test|dev|local|null|none|\.\.\.)$",
    re.I,
)
TOKEN_RE = re.compile(
    r"(?:sk_live_|rk_live_|ghp_|github_pat_|xox[abpr]-|AKIA[0-9A-Z]{12}|-----BEGIN|eyJ[A-Za-z0-9_-]{10,}\.|AIza[0-9A-Za-z_-]{20})"
)


def parse_dotenv(text: str) -> tuple[dict[str, str], dict[str, int], list[tuple[str, int]]]:
    """Return (values, line numbers, duplicates) for a dotenv file."""
    values: dict[str, str] = {}
    lines: dict[str, int] = {}
    dups: list[tuple[str, int]] = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_.-]*)\s*=\s*(.*)$", line)
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip()
        if val[:1] in ("'", '"') and val[-1:] == val[:1] and len(val) >= 2:
            val = val[1:-1]
        elif " #" in val:
            val = val.split(" #", 1)[0].strip()
        if key in values:
            dups.append((key, n))
        values[key] = val
        lines.setdefault(key, n)
    return values, lines, dups


def find_usages(sources: list[Source]) -> dict[str, list[tuple[str, int]]]:
    uses: dict[str, list[tuple[str, int]]] = {}

    def note(name: str, src: Source, idx: int) -> None:
        uses.setdefault(name, []).append((src.label, src.line_of(idx)))

    for s in sources:
        for rx in USAGE_PATTERNS:
            for m in rx.finditer(s.code):
                note(m.group(1), s, m.start())
        for m in DESTRUCTURE_RE.finditer(s.code):
            for part in m.group(1).split(","):
                name = part.split(":", 1)[0].split("=", 1)[0].strip()
                if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                    note(name, s, m.start())
        if SCHEMA_PARSE_RE.search(s.code):
            for m in SCHEMA_KEY_RE.finditer(s.code):
                note(m.group(1), s, m.start(1))
    return uses


def gitignore_ignores(gitignore: Path, name: str) -> bool:
    if not gitignore.is_file():
        return False
    ignored = False
    for raw in gitignore.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        neg = line.startswith("!")
        pat = line[1:] if neg else line
        pat = pat.lstrip("/").rstrip("/")
        if pat.startswith("**/"):
            pat = pat[3:]
        if fnmatch.fnmatch(name, pat):
            ignored = not neg
    return ignored


def check(
    sources: list[Source],
    example: Path | None,
    env: Path | None,
    gitignore: Path | None,
    allow: set[str],
    extra_files: list[Path],
    scattered_threshold: int = 5,
) -> list[Finding]:
    out: list[Finding] = []
    uses = find_usages(sources)
    for f in extra_files:
        for m in PRISMA_ENV_RE.finditer(f.read_text(encoding="utf-8", errors="replace")):
            uses.setdefault(m.group(1), []).append((str(f), 0))
    used = {k for k in uses if k not in RUNTIME_VARS and k not in allow and not k.startswith("npm_")}

    ex_vals: dict[str, str] = {}
    if example is not None:
        ex_vals, ex_lines, dups = parse_dotenv(example.read_text(encoding="utf-8", errors="replace"))
        for key, n in dups:
            out.append(Finding("env.duplicate_key", "low", str(example), n, f"{key} defined twice", "keep one"))
        for key in sorted(used - set(ex_vals)):
            file, line = uses[key][0]
            out.append(
                Finding(
                    "env.undocumented",
                    "medium",
                    file,
                    line,
                    f"{key} is read in code but missing from {example.name}",
                    f"add '{key}=' with a comment (required? format? example) to {example.name}",
                )
            )
        for key in sorted(set(ex_vals) - set(uses)):
            lib = key.startswith(LIBRARY_PREFIXES)
            out.append(
                Finding(
                    "env.unused",
                    "info" if lib else "low",
                    str(example),
                    ex_lines[key],
                    f"{key} is documented but never read in code" + (" (probably read by a library)" if lib else ""),
                    "remove it, or note which library/tool reads it",
                )
            )
        for key, val in ex_vals.items():
            if TOKEN_RE.search(val) or (
                SECRET_NAME_RE.search(key)
                and not PLACEHOLDER_RE.match(val)
                and len(val) >= 8
                and not re.match(r"^[a-z]+://(?:[^:@/]+@)?(?:localhost|127\.0\.0\.1|db|postgres|redis|mysql)\b", val)
            ):
                out.append(
                    Finding(
                        "env.example_secret",
                        "high",
                        str(example),
                        ex_lines[key],
                        f"{key} in {example.name} has a real-looking value ({len(val)} chars, hidden)",
                        "replace with an empty value or a placeholder; rotate it if it was ever real",
                    )
                )
        if gitignore is not None and gitignore_ignores(gitignore, example.name):
            out.append(
                Finding(
                    "env.example_ignored",
                    "low",
                    str(gitignore),
                    0,
                    f"{example.name} is ignored by .gitignore",
                    f"add '!{example.name}' after the .env* pattern",
                )
            )
    else:
        out.append(
            Finding(
                "env.no_example",
                "medium",
                "-",
                0,
                "no .env.example found",
                "create one listing every variable from the 'used' list (empty values)",
            )
        )

    if env is not None:
        env_vals, env_lines, _ = parse_dotenv(env.read_text(encoding="utf-8", errors="replace"))
        # Convention: an empty value in the example marks a required variable.
        required = {k for k, v in ex_vals.items() if v == ""} - set(env_vals)
        for key in sorted(required):
            out.append(
                Finding(
                    "env.missing_in_env",
                    "medium",
                    str(env),
                    0,
                    f"{key} is required (empty in the example) but not set in {env.name}",
                    "add it; startup validation should fail without it",
                )
            )
        for key in sorted(set(env_vals) - set(ex_vals) - used):
            out.append(
                Finding(
                    "env.extra_in_env",
                    "info",
                    str(env),
                    env_lines[key],
                    f"{key} is in {env.name} only",
                    "document it in the example or delete it",
                )
            )

    if gitignore is not None:
        root = gitignore.parent
        for name in (".env", ".env.local", ".env.production"):
            if (root / name).is_file() and not gitignore_ignores(gitignore, name):
                out.append(
                    Finding(
                        "env.file_not_ignored",
                        "high",
                        str(root / name),
                        0,
                        f"{name} exists and is not git-ignored",
                        "add '.env*' and '!.env.example' to .gitignore; if it was committed, rotate the secrets",
                    )
                )

    for s in sources:
        for m in re.finditer(
            r"\bprocess\.env\??\.([A-Z][A-Z0-9_]*)\s*(?:\|\||\?\?)\s*(['\"`])([^'\"`\n]{4,})\2", s.code
        ):
            name, val = m.group(1), m.group(3)
            if SECRET_NAME_RE.search(name) and not PLACEHOLDER_RE.match(val):
                line = s.line_of(m.start())
                if not s.ignored(line, "env.default_secret"):
                    out.append(
                        Finding(
                            "env.default_secret",
                            "medium",
                            s.label,
                            line,
                            f"{name} falls back to a hard-coded value when unset (value hidden)",
                            "fail at startup when a secret is missing; never ship a default secret",
                        )
                    )
    all_code = "\n".join(s.code for s in sources)
    if (
        sources
        and used
        and not SCHEMA_PARSE_RE.search(all_code)
        and not re.search(r"""['"](?:envalid|env-var|@t3-oss/env-core|env-schema)['"]""", all_code)
    ):
        out.append(
            Finding(
                "env.no_validation",
                "low",
                "-",
                0,
                "process.env is not validated at startup",
                "parse it once with zod (assets/env.ts) and import typed config everywhere",
            )
        )
    files_reading = sorted({s.label for s in sources if re.search(r"\bprocess\.env\b", s.code)})
    if len(files_reading) > scattered_threshold:
        out.append(
            Finding(
                "env.scattered",
                "info",
                "-",
                0,
                f"process.env is read in {len(files_reading)} files",
                "read it only in src/config/env.ts and export a typed object",
            )
        )
    for key in sorted(used | set(ex_vals)):
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*", key):
            where = uses[key][0] if key in uses else (str(example), 0)
            out.append(
                Finding(
                    "env.name_format",
                    "info",
                    where[0],
                    where[1],
                    f"{key} is not UPPER_SNAKE_CASE",
                    "rename for consistency (some platforms upper-case names)",
                )
            )
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="Compare .env.example with process.env usage in Node.js code (read-only; values never printed).",
        epilog="Exit codes: 0 = clean, 1 = findings at or above --fail-on, 2 = error.",
    )
    p.add_argument("paths", nargs="*", default=["."], help="source files/dirs (default .)")
    p.add_argument("--example", help="example file (default: .env.example in the first path, if present)")
    p.add_argument("--env", help="also compare a local .env file (values never printed)")
    p.add_argument("--gitignore", help=".gitignore to check (default: in the first path, if present)")
    p.add_argument("--allow", action="append", default=[], help="variable allowed without documentation (repeatable)")
    p.add_argument("--list", action="store_true", help="print every variable read and where, then exit 0")
    add_common_args(p)
    args = p.parse_args(argv)
    base = Path(args.paths[0]) if Path(args.paths[0]).is_dir() else Path(args.paths[0]).parent
    try:
        sources = iter_sources(args.paths, DEFAULT_EXCLUDES | set(args.exclude))
        example = (
            Path(args.example)
            if args.example
            else next(
                (
                    base / n
                    for n in (".env.example", ".env.sample", ".env.template", "example.env")
                    if (base / n).is_file()
                ),
                None,
            )
        )
        if example is not None and not example.is_file():
            raise OSError(f"{example}: not found")
        env = Path(args.env) if args.env else None
        if env is not None and not env.is_file():
            raise OSError(f"{env}: not found")
        gi = (
            Path(args.gitignore)
            if args.gitignore
            else (base / ".gitignore" if (base / ".gitignore").is_file() else None)
        )
        prisma = [
            f
            for raw in args.paths
            if Path(raw).is_dir()
            for f in Path(raw).rglob("*.prisma")
            if "node_modules" not in f.parts
        ]
        if args.list:
            for name, where in sorted(find_usages(sources).items()):
                print(
                    f"{name:32} " + ", ".join(f"{f}:{ln}" for f, ln in where[:3]) + (" ..." if len(where) > 3 else "")
                )
            return 0
        findings = check(sources, example, env, gi, set(args.allow), prisma)
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return report(findings, args, "env check", len(sources))


if __name__ == "__main__":
    sys.exit(main())
