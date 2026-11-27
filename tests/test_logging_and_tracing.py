import json

import pytest

from conftest import FIXTURES, load_script, rules, run_script, write

SKILL = "logging-and-tracing"
SCRIPT = "check_logging.py"
mod = load_script(SKILL, SCRIPT)
F = FIXTURES / SKILL


def test_noisy_app():
    findings, _ = mod.scan([str(F / "noisy-app")])
    got = {(f.rule, f.line) for f in findings}
    for item in [
        ("log.sensitive", 13),
        ("log.sensitive", 14),
        ("log.sensitive", 15),
        ("log.pino_error_dropped", 25),
        ("log.error_message_only", 26),
        ("log.error_message_only", 27),
        ("log.console", 15),
        ("log.level_hardcoded", 9),
        ("log.pretty_in_prod", 9),
        ("otel.late_init", 6),
        ("otel.no_shutdown", 6),
        ("log.interpolated", 16),
    ]:
        assert item in got, item
    assert "pino.no_redact" in rules(findings) and "request_id.missing" in rules(findings)
    # a constant message mentioning "token" is not a leak
    assert ("log.sensitive", 17) not in got


def test_good_app_is_clean():
    findings, n = mod.scan([str(F / "good-app")])
    assert n == 3 and findings == []


def test_assets_are_clean():
    from conftest import SKILLS

    findings, _ = mod.scan([str(SKILLS / SKILL / "assets")])
    assert findings == []


@pytest.mark.parametrize(
    "code,rule,sev",
    [
        ("logger.info({ authorization: req.headers.authorization });", "log.sensitive", "high"),
        ("req.log.info({ headers: req.headers }, 'in');", "log.sensitive", "high"),
        ("this.logger.log(`body ${JSON.stringify(req.body)}`);", "log.sensitive", "medium"),
        ("logger.info({ auth: req.headers['authorization'] }, 'in');", "log.sensitive", "high"),
        ("logger.warn(String(err));", "log.error_message_only", "low"),
        ("logger.error(`failed: ${err.message}`);", "log.error_message_only", "low"),
    ],
)
def test_single_rules(tmp_path, code, rule, sev):
    write(tmp_path, "x.js", code)
    assert (rule, sev) in {(f.rule, f.severity) for f in mod.scan([str(tmp_path)])[0]}


def test_pino_error_dropped_needs_pino(tmp_path):
    write(tmp_path, "x.js", "logger.error('failed', err);")
    assert "log.pino_error_dropped" not in rules(mod.scan([str(tmp_path)])[0])
    write(tmp_path, "l.js", "const pino = require('pino'); const logger = pino({ redact: ['x'] });")
    assert "log.pino_error_dropped" in rules(mod.scan([str(tmp_path)])[0])


def test_safe_header_fields(tmp_path):
    write(tmp_path, "x.js", "logger.info({ ua: req.headers['user-agent'], id: req.headers['x-request-id'] }, 'req');")
    assert mod.scan([str(tmp_path)])[0] == []


def test_empty_dir(tmp_path):
    assert mod.scan([str(tmp_path)]) == ([], 0)


def test_cli():
    r = run_script(SKILL, SCRIPT, str(F / "noisy-app"), "--json", "--min-severity", "medium")
    data = json.loads(r.stdout)
    assert r.returncode == 1 and {f["severity"] for f in data["findings"]} <= {"medium", "high"}
    assert run_script(SKILL, SCRIPT, str(F / "noisy-app"), "--fail-on", "none").returncode == 0
    assert run_script(SKILL, SCRIPT, str(F / "good-app")).returncode == 0
    assert run_script(SKILL, SCRIPT, "/nonexistent").returncode == 2
