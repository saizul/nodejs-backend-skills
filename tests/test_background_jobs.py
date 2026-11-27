import json

import pytest

from conftest import FIXTURES, SKILLS, load_script, rules, run_script, write

SKILL = "background-jobs"
SCRIPT = "check_bullmq.py"
mod = load_script(SKILL, SCRIPT)
F = FIXTURES / SKILL


def test_fragile():
    findings, _ = mod.scan([str(F / "fragile")])
    got = {(f.rule, f.line) for f in findings}
    for item in [
        ("bullmq.worker_redis_retries", 4),
        ("bullmq.no_connection", 5),
        ("bullmq.queue_scheduler", 6),
        ("bullmq.large_payload", 9),
        ("bullmq.no_attempts", 9),
        ("bullmq.no_attempts", 10),
        ("bullmq.repeat_legacy", 10),
        ("bullmq.attempts_no_backoff", 11),
        ("bullmq.no_job_id", 9),
        ("bullmq.high_concurrency", 17),
    ]:
        assert item in got, item
    for rule in ("bullmq.no_retention", "bullmq.no_error_listener", "bullmq.no_failed_listener", "bullmq.no_close"):
        assert rule in rules(findings)
    assert not any(line == 13 for _, line in got)  # list.add?.() is not a queue


def test_solid_is_clean():
    assert mod.scan([str(F / "solid")])[0] == []


def test_template_asset_is_clean():
    assert mod.scan([str(SKILLS / SKILL / "assets")])[0] == []


def test_files_without_bullmq_are_ignored(tmp_path):
    write(tmp_path, "a.js", "const q = new Queue(); q.add(1);")
    assert mod.scan([str(tmp_path)])[0] == []


def test_legacy_bull(tmp_path):
    write(tmp_path, "a.js", "const Queue = require('bull');\n")
    assert rules(mod.scan([str(tmp_path)])[0]) == {"bull.legacy"}


@pytest.mark.parametrize(
    "extra,absent",
    [
        ("worker.on('error', log);", "bullmq.no_error_listener"),
        ("worker.on('failed', log);", "bullmq.no_failed_listener"),
        ("await worker.close();", "bullmq.no_close"),
    ],
)
def test_worker_project_checks(tmp_path, extra, absent):
    base = "import { Worker } from 'bullmq';\nconst worker = new Worker('q', fn, { connection });\n"
    write(tmp_path, "w.ts", base)
    assert absent in rules(mod.scan([str(tmp_path)])[0])
    write(tmp_path, "w.ts", base + extra)
    assert absent not in rules(mod.scan([str(tmp_path)])[0])


def test_cli():
    r = run_script(SKILL, SCRIPT, str(F / "fragile"), "--json")
    data = json.loads(r.stdout)
    assert r.returncode == 1 and data["summary"]["medium"] == 4
    assert run_script(SKILL, SCRIPT, str(F / "fragile"), "--fail-on", "high").returncode == 0
    assert run_script(SKILL, SCRIPT, str(F / "solid")).returncode == 0
    assert run_script(SKILL, SCRIPT, "/nonexistent").returncode == 2
