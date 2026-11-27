import json

import pytest

from conftest import FIXTURES, load_script, rules, run_script, write

SKILL = "node-security-review"
SCRIPT = "scan_node_security.py"
mod = load_script(SKILL, SCRIPT)
VULN = FIXTURES / SKILL / "vulnerable-app"
CLEAN = FIXTURES / SKILL / "clean-app"


def scan_text(tmp_path, text, name="app.js"):
    write(tmp_path, name, text)
    findings, _ = mod.scan([str(tmp_path)])
    return findings


def test_vulnerable_app_findings():
    findings, n = mod.scan([str(VULN)])
    assert n == 2  # node_modules is skipped
    expected = {
        "secret.hardcoded",
        "cors.credentials_any_origin",
        "code.eval",
        "exec.shell_injection",
        "path.traversal",
        "sql.injection",
        "tls.disabled",
        "code.new_function",
        "jwt.none_alg",
        "app.no_security_headers",
        "session.cookie_flags",
        "jwt.no_algorithms",
        "cookie.flags",
        "redirect.open",
        "mass_assignment",
        "crypto.insecure_random",
        "error.stack_leak",
        "jwt.ignore_expiration",
        "exec.shell_true",
        "proto.merge",
        "code.string_timer",
        "regex.user_input",
        "app.no_rate_limit",
        "crypto.weak_hash",
    }
    assert expected <= rules(findings)


def test_comments_and_strings_are_not_code():
    findings, _ = mod.scan([str(VULN)])
    evals = [f for f in findings if f.rule == "code.eval"]
    assert [f.line for f in evals] == [16]


def test_inline_ignore():
    findings, _ = mod.scan([str(VULN)])
    admin = [f for f in findings if f.file.endswith("admin.ts")]
    # jwt.no_algorithms ignored on line 24, but jwt.none_alg on the same line is not
    assert not any(f.rule == "jwt.no_algorithms" and f.line == 24 for f in admin)
    assert any(f.rule == "jwt.none_alg" and f.line == 24 for f in admin)
    # bare ignore hides the hard-coded apiKey
    assert not any(f.rule == "secret.hardcoded" for f in admin)


def test_clean_app_has_no_findings():
    findings, _ = mod.scan([str(CLEAN)])
    assert findings == []


def test_secret_values_never_printed():
    r = run_script(SKILL, SCRIPT, str(VULN), "--json")
    assert "not-a-real-secret-value" not in r.stdout
    assert "literal-signing-key" not in r.stdout
    assert r.returncode == 1


@pytest.mark.parametrize(
    "code,rule",
    [
        ("const { execSync } = require('child_process');\nexecSync('tar xzf ' + file);", "exec.shell_injection"),
        ("import cp from 'node:child_process';\ncp.exec(`git log ${ref}`);", "exec.shell_injection"),
        ("await pool.query('SELECT * FROM t WHERE id = ' + id);", "sql.injection"),
        ("await prisma.$queryRawUnsafe(`SELECT * FROM t WHERE id = ${id}`);", "sql.injection"),
        ("fs.readFile(path.resolve('data', req.query.file), cb);", "path.traversal"),
        ("reply.setCookie('sid', v, { httpOnly: true });", "cookie.flags"),
        ("res.cookie('sid', v, { httpOnly: false, secure: true });", "cookie.flags"),
        ("process.env.NODE_TLS_REJECT_UNAUTHORIZED = '0';", "tls.disabled"),
        ("const otp = Math.floor(Math.random() * 1e6); // otp", "crypto.insecure_random"),
        ("await jwtVerify(token, key);", "jwt.no_algorithms"),
        ("const claims = jwt.decode(token);", "jwt.decode"),
        ("const m = await import(req.params.plugin);", "require.user_input"),
        ("await Order.findByIdAndUpdate(id, req.body);", "mass_assignment"),
        ("const password = 'hunter2hunter2';", "secret.hardcoded"),
        ("vm.runInNewContext(code, sandbox);", "code.vm"),
    ],
)
def test_single_rules(tmp_path, code, rule):
    assert rule in rules(scan_text(tmp_path, code))


@pytest.mark.parametrize(
    "code",
    [
        "const re = /x/; re.exec(input);",
        "execFile('git', ['log', ref]);",
        "await pool.query('SELECT * FROM t WHERE id = $1', [id]);",
        "await sql`SELECT * FROM t WHERE id = ${id}`;",
        "await prisma.$queryRaw`SELECT * FROM t WHERE id = ${id}`;",
        "res.cookie('sid', v, { httpOnly: true, secure: true, sameSite: 'lax' });",
        "const passwordField = 'password-input';",
        "const token = process.env.API_TOKEN;",
        "const msg = 'Wrong password, please try again';",
        "jwt.verify(t, process.env.K, { algorithms: ['RS256'] });",
        "const jitter = Math.random() * 100;",
        "res.sendFile(path.basename(req.params.f), { root: dir });",
    ],
)
def test_safe_patterns(tmp_path, code):
    assert scan_text(tmp_path, code) == []


@pytest.mark.parametrize(
    "code,missing",
    [
        ("import Fastify from 'fastify';\nconst app = Fastify({ logger: true });", True),
        (
            "import Fastify from 'fastify';\nimport helmet from '@fastify/helmet';\nconst app = Fastify({});\n"
            "await app.register(helmet);",
            False,
        ),
        ("import { Hono } from 'hono';\nconst app = new Hono();", True),
        (
            "import { Hono } from 'hono';\nimport { secureHeaders } from 'hono/secure-headers';\nconst app = new Hono();\n"
            "app.use(secureHeaders());",
            False,
        ),
        ("const app = await NestFactory.create(AppModule);", True),
    ],
)
def test_security_headers_per_framework(tmp_path, code, missing):
    assert ("app.no_security_headers" in rules(scan_text(tmp_path, code, "main.ts"))) is missing


def test_rate_limit_from_package_json(tmp_path):
    write(tmp_path, "package.json", json.dumps({"dependencies": {"express-rate-limit": "^7", "helmet": "^8"}}))
    found = rules(scan_text(tmp_path, "const app = express();"))
    assert "app.no_rate_limit" not in found and "app.no_security_headers" not in found


def test_tests_skipped_by_default(tmp_path):
    write(tmp_path, "src/__tests__/x.test.js", "eval('1')")
    write(tmp_path, "src/y.spec.ts", "eval('1')")
    assert mod.scan([str(tmp_path)])[0] == []
    assert len(mod.scan([str(tmp_path)], include_tests=True)[0]) == 2


def test_strip_comments_keeps_offsets():
    src = "a // c\nb /* x\ny */ c\n`t ${ '/*' } u` // z\n"
    out = mod.strip_comments(src)
    assert len(out) == len(src) and out.count("\n") == src.count("\n")
    assert "c\n" not in out.split("\n")[0] and "x" not in out and "z" not in out
    assert "'/*'" in out
    assert "/*" not in mod.strip_comments(src, blank_strings=True)


def test_cli(tmp_path):
    assert run_script(SKILL, SCRIPT, str(CLEAN)).returncode == 0
    r = run_script(SKILL, SCRIPT, str(VULN), "--fail-on", "none")
    assert r.returncode == 0 and "node security review" in r.stdout
    r = run_script(SKILL, SCRIPT, str(VULN), "--json", "--min-severity", "high", "--ignore", "secret")
    data = json.loads(r.stdout)
    assert all(f["severity"] == "high" for f in data["findings"])
    assert not any(f["rule"].startswith("secret") for f in data["findings"])
    # duplicates on the same line are reported once
    keys = [(f["rule"], f["file"], f["line"]) for f in data["findings"]]
    assert len(keys) == len(set(keys))
    assert run_script(SKILL, SCRIPT, str(tmp_path / "missing")).returncode == 2
    assert run_script(SKILL, SCRIPT, "--help").returncode == 0
