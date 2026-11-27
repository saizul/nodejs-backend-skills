#!/usr/bin/env python3
"""Scan Node.js JavaScript/TypeScript source for common security mistakes.

Static, read-only, text-based (no Node.js needed). Rules:
  code.eval, code.new_function, code.string_timer, code.vm      dynamic code execution
  exec.shell_injection, exec.shell_true                         child_process misuse
  path.traversal                                                request input in file paths
  sql.injection                                                 SQL built with ${} or +
  jwt.no_algorithms, jwt.none_alg, jwt.ignore_expiration, jwt.decode
  cookie.flags, session.cookie_flags                            httpOnly / secure / sameSite
  secret.hardcoded                                              literal secrets (value never printed)
  tls.disabled, cors.credentials_any_origin, crypto.weak_hash, crypto.insecure_random
  redirect.open, regex.user_input, require.user_input, mass_assignment, proto.merge
  error.stack_leak                                              stack traces sent to clients
  app.no_security_headers, app.no_rate_limit                    project-level hints

Suppress one line with a comment containing "nodeskills-ignore" (optionally followed
by rule ids) on that line or the line above.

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


REQ_INPUT = r"(?:\breq|\brequest|\bctx\.request|\bctx|\bc\.req)\.(?:params|query|body|headers|cookies|file|files|param\(|query\(|json\(|path)"
REQ_INPUT_RE = re.compile(REQ_INPUT)
SECRET_KEY_RE = re.compile(
    r"""(?<![\w$])["']?([\w$]*?(?:secret|password|passwd|pwd|api_?key|apikey|access_?token|auth_?token|"""
    r"""private_?key|client_?secret|jwt_?key|signing_?key)[\w$]*)["']?\s*[:=]\s*(["'`])([^"'`\n]{8,})\2""",
    re.I,
)
PLACEHOLDER_RE = re.compile(r"^(?:<.*>|\$\{.*\}|x+|\*+|your[-_ ].*|example.*|placeholder.*|test|redacted)$", re.I)

FILE_SINK_RE = re.compile(
    r"(?:\bpath\.(?:join|resolve)|\b(?:res|reply)\.(?:sendFile|download|attachment)|\bfs(?:\.promises)?\.\w+|"
    r"(?<![\w.$])(?:readFile|readFileSync|writeFile|writeFileSync|createReadStream|createWriteStream|unlink|"
    r"unlinkSync|readdir|stat|rm|rmSync|open))\s*\("
)
EXEC_RE = re.compile(r"(?:(?<![\w.$])|\b(?:child_process|childProcess|cp)\.)(exec|execSync)\s*\(")
SPAWN_RE = re.compile(r"(?<![\w$])(?:spawn|spawnSync|execFile|execFileSync)\s*\(")
SQL_CALL_RE = re.compile(r"\.(?:query|execute|raw|unsafe|\$queryRawUnsafe|\$executeRawUnsafe|whereRaw|knexRaw)\s*\(")
SQL_WORDS_RE = re.compile(r"\b(?:select|insert\s+into|update|delete\s+from|where|order\s+by|values)\b", re.I)
JWT_VERIFY_RE = re.compile(r"\b(?:jwt|jsonwebtoken|JWT)\.verify\s*\(")
JWT_BARE_VERIFY_RE = re.compile(r"(?<![\w.$])verify\s*\(")
JOSE_VERIFY_RE = re.compile(r"(?<![\w.$])jwtVerify\s*\(")
COOKIE_RE = re.compile(
    r"\b(?:res|reply|response|ctx\.cookies|cookies)\.(?:cookie|setCookie|set)\s*\(|(?<![\w.$])setCookie\s*\(\s*c\s*,"
)
SESSION_RE = re.compile(r"(?<![\w.$])(?:session|cookieSession|expressSession)\s*\(\s*\{")
APP_RE = {
    "express": re.compile(r"(?<![\w.$])express\s*\(\s*\)"),
    "fastify": re.compile(r"(?<![\w.$])[Ff]astify\s*\(\s*[{)]"),
    "nestjs": re.compile(r"\bNestFactory\.create\s*[<(]"),
    "hono": re.compile(r"\bnew\s+Hono\s*[<(]"),
}
HEADERS_HINT = {
    "express": re.compile(r"""['"]helmet['"]"""),
    "nestjs": re.compile(r"""['"](?:helmet|@fastify/helmet)['"]"""),
    "fastify": re.compile(r"""['"]@fastify/helmet['"]|['"]fastify-helmet['"]"""),
    "hono": re.compile(r"""['"]hono/secure-headers['"]|\bsecureHeaders\s*\("""),
}
RATE_LIMIT_RE = re.compile(
    r"""['"](?:express-rate-limit|rate-limiter-flexible|express-slow-down|@fastify/rate-limit|fastify-rate-limit|"""
    r"""@nestjs/throttler|hono-rate-limiter|@upstash/ratelimit|express-brute)['"]"""
)


def _f(src: Source, idx: int, rule: str, severity: str, message: str, fix: str) -> Finding | None:
    line = src.line_of(idx)
    if src.ignored(line, rule):
        return None
    return Finding(rule, severity, src.label, line, message, fix)


def scan_source(src: Source) -> list[Finding]:
    code = src.code
    out: list[Finding | None] = []
    add = out.append

    for m in re.finditer(r"(?<![\w.$])eval\s*\(", src.bare):
        add(
            _f(
                src,
                m.start(),
                "code.eval",
                "high",
                "eval() executes arbitrary code",
                "parse data with JSON.parse or a lookup table; never eval input",
            )
        )
    for m in re.finditer(r"\bnew\s+Function\s*\(", src.bare):
        add(
            _f(
                src,
                m.start(),
                "code.new_function",
                "high",
                "new Function() compiles a string into code",
                "replace with a real function or a whitelist of operations",
            )
        )
    for m in re.finditer(r"(?<![\w.$])(?:setTimeout|setInterval)\s*\(\s*['\"`]", code):
        add(
            _f(
                src,
                m.start(),
                "code.string_timer",
                "medium",
                "timer called with a string (implicit eval)",
                "pass a function: setTimeout(() => work(), ms)",
            )
        )
    for m in re.finditer(r"\bvm\.(?:runInNewContext|runInThisContext|runInContext|Script|compileFunction)\b", src.bare):
        add(
            _f(
                src,
                m.start(),
                "code.vm",
                "medium",
                "node:vm is not a security sandbox",
                "do not run untrusted code with vm; use an isolated process/container if you must",
            )
        )

    uses_cp = "child_process" in code
    if uses_cp:
        for m in EXEC_RE.finditer(code):
            args = call_args(code, m.end() - 1)
            first = args.split(",", 1)[0] if not args.lstrip().startswith("`") else args
            dynamic = ("`" in first and "${" in first) or re.search(r"['\"`]\s*\+|\+\s*['\"`]", first)
            if dynamic or REQ_INPUT_RE.search(args):
                add(
                    _f(
                        src,
                        m.start(),
                        "exec.shell_injection",
                        "high",
                        f"{m.group(1)}() runs a shell command built from variables (command injection)",
                        "use execFile/spawn with an argument array and no shell; validate input against a whitelist",
                    )
                )
        for m in SPAWN_RE.finditer(code):
            args = call_args(code, m.end() - 1)
            if re.search(r"\bshell\s*:\s*true\b", args):
                add(
                    _f(
                        src,
                        m.start(),
                        "exec.shell_true",
                        "medium",
                        "spawn/execFile with shell: true re-enables shell parsing",
                        "remove shell: true and pass arguments as an array",
                    )
                )

    for m in FILE_SINK_RE.finditer(code):
        args = call_args(code, m.end() - 1)
        if REQ_INPUT_RE.search(args) and not re.search(r"\bbasename\s*\(|\broot\s*:", args):
            add(
                _f(
                    src,
                    m.start(),
                    "path.traversal",
                    "high",
                    "request input used in a file path (path traversal: ../../etc/passwd)",
                    "resolve against a base dir and check the result starts with it, or map ids to files; "
                    "for sendFile pass { root }",
                )
            )

    for m in SQL_CALL_RE.finditer(code):
        args = call_args(code, m.end() - 1)
        first = args.lstrip()
        if not SQL_WORDS_RE.search(first[:400]):
            continue
        tpl = first.startswith("`") and "${" in first.split("`", 2)[1] if first.startswith("`") else False
        concat = bool(re.match(r"""(["'])(?:(?!\1).)*\1\s*\+""", first)) or bool(re.match(r"`[^`]*`\s*\+", first))
        if tpl or concat:
            add(
                _f(
                    src,
                    m.start(),
                    "sql.injection",
                    "high",
                    "SQL string built with ${...} or + (SQL injection)",
                    "use placeholders ($1 / ?) with a values array, or a tagged template (sql`...`, Prisma $queryRaw`...`)",
                )
            )

    imports_bare_verify = bool(re.search(r"import\s*\{[^}]*\bverify\b[^}]*\}\s*from\s*['\"]jsonwebtoken['\"]", code))
    verify_iters = list(JWT_VERIFY_RE.finditer(code))
    if imports_bare_verify:
        verify_iters += list(JWT_BARE_VERIFY_RE.finditer(code))
    for m in verify_iters:
        args = call_args(code, m.end() - 1)
        if "algorithms" not in args:
            add(
                _f(
                    src,
                    m.start(),
                    "jwt.no_algorithms",
                    "medium",
                    "jwt.verify() without an algorithms allow-list",
                    "pass { algorithms: ['HS256'] } (or RS256/ES256), plus issuer and audience",
                )
            )
        if re.search(r"\bignoreExpiration\s*:\s*true", args):
            add(
                _f(
                    src,
                    m.start(),
                    "jwt.ignore_expiration",
                    "medium",
                    "jwt.verify() with ignoreExpiration: true",
                    "remove it; use short-lived tokens and refresh tokens",
                )
            )
    for m in JOSE_VERIFY_RE.finditer(code):
        if "algorithms" not in call_args(code, m.end() - 1):
            add(
                _f(
                    src,
                    m.start(),
                    "jwt.no_algorithms",
                    "low",
                    "jose jwtVerify() without algorithms",
                    "pass { algorithms: ['ES256'], issuer, audience }",
                )
            )
    for m in re.finditer(r"""\balgorithms?\s*:\s*\[?\s*['"]none['"]""", code, re.I):
        add(
            _f(
                src,
                m.start(),
                "jwt.none_alg",
                "high",
                "JWT algorithm 'none' accepts unsigned tokens",
                "allow only the signing algorithm you use",
            )
        )
    for m in re.finditer(r"\b(?:jwt|jsonwebtoken)\.decode\s*\(", code):
        add(
            _f(
                src,
                m.start(),
                "jwt.decode",
                "info",
                "jwt.decode() does not verify the signature",
                "never trust decoded claims for auth; use jwt.verify()",
            )
        )

    for m in COOKIE_RE.finditer(code):
        args = call_args(code, m.end() - 1)
        if m.group(0).endswith(".set(") and "ctx.cookies" not in m.group(0) and "cookies.set" not in m.group(0):
            continue
        missing = [flag for flag in ("httpOnly", "secure") if not re.search(rf"\b{flag}\b", args, re.I)]
        explicit_off = re.findall(r"\b(httpOnly|secure)\s*:\s*false\b", args, re.I)
        if missing or explicit_off:
            what = ", ".join(missing + [f"{x}: false" for x in explicit_off])
            add(
                _f(
                    src,
                    m.start(),
                    "cookie.flags",
                    "medium",
                    f"cookie set without safe flags ({what})",
                    "set { httpOnly: true, secure: true, sameSite: 'lax' } (secure may be off only on localhost)",
                )
            )
    for m in SESSION_RE.finditer(code):
        args = call_args(code, code.index("(", m.start()))
        cookie = re.search(r"\bcookie\s*:\s*\{([^}]*)\}", args)
        body = cookie.group(1) if cookie else ""
        problems = []
        if not re.search(r"\bsecure\s*:\s*(?!false)", body):
            problems.append("secure")
        if re.search(r"\bhttpOnly\s*:\s*false", body):
            problems.append("httpOnly: false")
        if problems:
            add(
                _f(
                    src,
                    m.start(),
                    "session.cookie_flags",
                    "medium",
                    f"session cookie missing {', '.join(problems)}",
                    "cookie: { secure: true, httpOnly: true, sameSite: 'lax' } and app.set('trust proxy', 1) behind a proxy",
                )
            )

    for m in SECRET_KEY_RE.finditer(code):
        key, value = m.group(1), m.group(3)
        if " " in value.strip() or PLACEHOLDER_RE.match(value) or "process.env" in value or "${" in value:
            continue
        if re.search(r"(?:name|field|label|type|header|url|path|route|message|key_?name|policy)$", key, re.I):
            continue
        add(
            _f(
                src,
                m.start(),
                "secret.hardcoded",
                "high",
                f"'{key}' is a hard-coded literal ({len(value)} chars, value hidden)",
                "load it from the environment/secret manager and rotate the leaked value",
            )
        )
    for m in re.finditer(r"\b(?:jwt|jsonwebtoken)\.(?:sign|verify)\s*\(", code):
        args = call_args(code, m.end() - 1)
        parts = [a.strip() for a in args.split(",")]
        if len(parts) >= 2 and re.match(r"""^(["'`])[^"'`]{4,}\1$""", parts[1]) and "${" not in parts[1]:
            add(
                _f(
                    src,
                    m.start(),
                    "secret.hardcoded",
                    "high",
                    "JWT signed/verified with a literal key (value hidden)",
                    "use process.env.JWT_SECRET (32+ random bytes) or an asymmetric key; rotate it",
                )
            )

    for m in re.finditer(
        r"\brejectUnauthorized\s*:\s*false\b|NODE_TLS_REJECT_UNAUTHORIZED['\"]?\]?\s*=\s*['\"]?0", code
    ):
        add(
            _f(
                src,
                m.start(),
                "tls.disabled",
                "high",
                "TLS certificate verification disabled",
                "remove it; for private CAs pass the CA with { ca } or NODE_EXTRA_CA_CERTS",
            )
        )
    for m in re.finditer(r"(?<![\w.$])cors\s*\(\s*\{", code):
        args = call_args(code, code.index("(", m.start()))
        if re.search(r"\bcredentials\s*:\s*true", args) and re.search(r"""\borigin\s*:\s*(?:true|['"]\*['"])""", args):
            add(
                _f(
                    src,
                    m.start(),
                    "cors.credentials_any_origin",
                    "high",
                    "CORS reflects any origin with credentials",
                    "use an explicit origin allow-list when credentials: true",
                )
            )
    for m in re.finditer(r"""\bcreateHash\s*\(\s*['"](md5|sha1)['"]""", code, re.I):
        add(
            _f(
                src,
                m.start(),
                "crypto.weak_hash",
                "low",
                f"{m.group(1)} is broken for security use",
                "fine for cache keys/ETags; for passwords use argon2/bcrypt/scrypt, for integrity use sha256",
            )
        )
    for m in re.finditer(r"\bMath\.random\s*\(\s*\)", code):
        line = src.lines[src.line_of(m.start()) - 1] if src.lines else ""
        if re.search(r"token|secret|password|otp|nonce|salt|session|reset|api_?key|code", line, re.I):
            add(
                _f(
                    src,
                    m.start(),
                    "crypto.insecure_random",
                    "medium",
                    "Math.random() used for a security value",
                    "use crypto.randomBytes(32).toString('base64url') or crypto.randomUUID()",
                )
            )

    for m in re.finditer(r"\b(?:res|reply|ctx|c)\.redirect\s*\(", code):
        if REQ_INPUT_RE.search(call_args(code, m.end() - 1)):
            add(
                _f(
                    src,
                    m.start(),
                    "redirect.open",
                    "medium",
                    "redirect target taken from the request (open redirect)",
                    "allow only relative paths or an allow-list of hosts",
                )
            )
    for m in re.finditer(r"\bnew\s+RegExp\s*\(|(?<![\w.$])RegExp\s*\(", code):
        if REQ_INPUT_RE.search(call_args(code, m.end() - 1)):
            add(
                _f(
                    src,
                    m.start(),
                    "regex.user_input",
                    "medium",
                    "RegExp built from request input (ReDoS / injection)",
                    "escape input or use string methods (includes/startsWith); cap input length",
                )
            )
    for m in re.finditer(r"(?<![\w.$])(?:require|import)\s*\(", code):
        if REQ_INPUT_RE.search(call_args(code, m.end() - 1)):
            add(
                _f(
                    src,
                    m.start(),
                    "require.user_input",
                    "high",
                    "module path from request input",
                    "map allowed names to modules explicitly",
                )
            )
    for m in re.finditer(
        r"\.(?:create|insert|insertOne|update|updateOne|findOneAndUpdate|findByIdAndUpdate|upsert|build)\s*\(|\bnew\s+[A-Z]\w*\s*\(",
        code,
    ):
        args = call_args(code, m.end() - 1)
        if re.search(
            r"(?:^|,)\s*(?:\{\s*\.\.\.\s*)?(?:req|request|ctx\.request)\.body\s*\}?\s*(?:,|$)"
            r"|(?:data|\$set)\s*:\s*(?:req|request)\.body\b",
            args,
        ):
            add(
                _f(
                    src,
                    m.start(),
                    "mass_assignment",
                    "medium",
                    "request body passed straight to the database (mass assignment)",
                    "validate with a schema (zod/valibot/class-validator) and pick allowed fields",
                )
            )
    for m in re.finditer(
        r"(?<![\w$])(?:_\.|lodash\.)?(?:merge|defaultsDeep|mergeWith|set|setWith)\s*\(|\bObject\.assign\s*\(", code
    ):
        args = call_args(code, m.end() - 1)
        if re.search(r"(?:req|request)\.(?:body|query)\b", args) and (
            "merge" in m.group(0) or "defaultsDeep" in m.group(0) or "set" in m.group(0)
        ):
            add(
                _f(
                    src,
                    m.start(),
                    "proto.merge",
                    "medium",
                    "deep merge of request input (prototype pollution)",
                    "validate input first; reject __proto__/constructor keys; use Object.create(null) targets",
                )
            )

    for m in re.finditer(r"\.(?:send|json|end|write)\s*\(", code):
        args = call_args(code, m.end() - 1, limit=600)
        if re.search(r"\b(?:err|error|e|ex)\.stack\b", args):
            add(
                _f(
                    src,
                    m.start(),
                    "error.stack_leak",
                    "medium",
                    "stack trace sent in an HTTP response",
                    "log the error server-side; return a generic problem+json body with a request id",
                )
            )
    return [f for f in out if f]


def project_checks(sources: list[Source], extra_text: str) -> list[Finding]:
    """Hints that depend on the whole project (headers, rate limiting)."""
    all_code = "\n".join(s.code for s in sources) + "\n" + extra_text
    out = []
    for fw, rx in APP_RE.items():
        hits = [(s, m) for s in sources for m in rx.finditer(s.code)]
        if not hits:
            continue
        s, m = hits[0]
        line = s.line_of(m.start())
        if not HEADERS_HINT[fw].search(all_code) and not s.ignored(line, "app.no_security_headers"):
            plugin = {
                "express": "helmet",
                "nestjs": "helmet",
                "fastify": "@fastify/helmet",
                "hono": "hono/secure-headers",
            }[fw]
            out.append(
                Finding(
                    "app.no_security_headers",
                    "medium",
                    s.label,
                    line,
                    f"{fw} app without security headers middleware",
                    f"add {plugin} (or set headers at the proxy)",
                )
            )
        if not RATE_LIMIT_RE.search(all_code) and not s.ignored(line, "app.no_rate_limit"):
            out.append(
                Finding(
                    "app.no_rate_limit",
                    "low",
                    s.label,
                    line,
                    f"{fw} app without a rate limiter (login/reset endpoints can be brute-forced)",
                    "add express-rate-limit / @fastify/rate-limit / @nestjs/throttler, or confirm the gateway limits",
                )
            )
    return out


def scan(paths: list[str], excludes: set[str] | None = None, include_tests: bool = False) -> tuple[list[Finding], int]:
    sources = iter_sources(paths, DEFAULT_EXCLUDES | (excludes or set()), include_tests=include_tests)
    findings: list[Finding] = []
    for s in sources:
        findings += scan_source(s)
    extra = ""
    for raw in paths:
        pkg = Path(raw) / "package.json"
        if pkg.is_file():
            extra += pkg.read_text(encoding="utf-8", errors="replace")
    findings += project_checks(sources, extra)
    return findings, len(sources)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="Scan Node.js JS/TS source for security mistakes (read-only, offline).",
        epilog="Exit codes: 0 = clean, 1 = findings at or above --fail-on, 2 = error.",
    )
    p.add_argument("paths", nargs="+", help="files or directories (node_modules, dist, build are skipped)")
    p.add_argument("--include-tests", action="store_true", help="also scan test/spec files")
    add_common_args(p)
    args = p.parse_args(argv)
    try:
        findings, n = scan(args.paths, set(args.exclude), args.include_tests)
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return report(findings, args, "node security review", n)


if __name__ == "__main__":
    sys.exit(main())
