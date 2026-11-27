import json

import pytest

from conftest import FIXTURES, load_script, rules, run_script, write

SKILL = "error-handling-patterns"
SCRIPT = "check_error_handling.py"
mod = load_script(SKILL, SCRIPT)
F = FIXTURES / SKILL


def test_express4_app():
    findings, _ = mod.scan([str(F / "express4-app")])
    by_rule = {}
    for f in findings:
        by_rule.setdefault(f.rule, []).append(f.line)
    assert by_rule["express.async_unhandled"] == [4, 28]  # /safe has try, /wrapped uses asyncHandler
    assert sorted(by_rule["catch.empty"]) == [24, 29]
    assert by_rule["promise.async_executor"] == [34]
    assert by_rule["throw.literal"] == [40]
    assert by_rule["process.handler_no_exit"] == [43]
    assert by_rule["error.raw_to_client"] == [30]
    assert "express.no_error_handler" in by_rule
    assert "process.no_rejection_handler" in by_rule
    assert "process.no_exception_handler" not in by_rule


def test_express5_app_is_clean():
    findings, _ = mod.scan([str(F / "express5-app")])
    assert findings == []


def test_express_major_detection():
    assert mod.express_major([str(F / "express4-app")]) == 4
    assert mod.express_major([str(F / "express5-app" / "src")]) == 5


def test_async_handlers_ok_on_express5_or_with_patch(tmp_path):
    code = "const app = express();\napp.get('/x', async (req, res) => { res.json(await db.q()); });\n"
    write(tmp_path, "a.js", code)
    assert "express.async_unhandled" not in rules(mod.scan([str(tmp_path)], major=5)[0])
    assert "express.async_unhandled" in rules(mod.scan([str(tmp_path)], major=4)[0])
    write(tmp_path, "b.js", "require('express-async-errors');")
    assert "express.async_unhandled" not in rules(mod.scan([str(tmp_path)], major=4)[0])


@pytest.mark.parametrize(
    "code,rule",
    [
        ("try { a() } catch (e) { }", "catch.empty"),
        ("p.catch(noop);", "catch.empty"),
        ("p.catch((err) => undefined);", "catch.empty"),
        ("throw { code: 1 };", "throw.literal"),
        ("throw `bad ${x}`;", "throw.literal"),
        ("res.status(502).send(err);", "error.raw_to_client"),
    ],
)
def test_single_rules(tmp_path, code, rule):
    write(tmp_path, "x.js", code)
    assert rule in rules(mod.scan([str(tmp_path)])[0])


@pytest.mark.parametrize(
    "code",
    [
        "try { a() } catch (e) { log(e) }",
        "p.catch((err) => logger.warn({ err }, 'x'));",
        "throw new Error('x', { cause: err });",
        "res.status(400).json({ error: err.message });",
        "const s = 'catch (e) {}';",
    ],
)
def test_safe_patterns(tmp_path, code):
    write(tmp_path, "x.js", code)
    assert mod.scan([str(tmp_path)])[0] == []


def test_fastify_default_handler_is_info(tmp_path):
    write(
        tmp_path,
        "s.js",
        "const app = Fastify({ logger: true });\nprocess.on('unhandledRejection', f);\n"
        "process.on('uncaughtException', (e) => { log(e); process.exit(1); });\napp.listen({ port: 3000 });",
    )
    findings = mod.scan([str(tmp_path)])[0]
    assert [(f.rule, f.severity) for f in findings] == [("fastify.no_error_handler", "info")]


def test_cli():
    r = run_script(SKILL, SCRIPT, str(F / "express4-app"), "--json")
    data = json.loads(r.stdout)
    assert r.returncode == 1 and data["summary"]["high"] == 2
    r = run_script(SKILL, SCRIPT, str(F / "express4-app"), "--express-major", "5", "--json")
    assert json.loads(r.stdout)["summary"]["high"] == 0
    assert run_script(SKILL, SCRIPT, str(F / "express5-app")).returncode == 0
    assert run_script(SKILL, SCRIPT, "/nonexistent/path").returncode == 2
