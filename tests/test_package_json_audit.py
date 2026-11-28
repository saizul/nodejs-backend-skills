import json

import pytest

from conftest import FIXTURES, load_script, run_script, write

SKILL = "package-json-audit"
mod = load_script(SKILL, "audit_package_json.py")
tri = load_script(SKILL, "triage_npm_audit.py")
F = FIXTURES / SKILL


def audit_rules(pkg, folder=None, nm=False):
    return {(f.rule, f.where) for f in mod.audit(pkg, folder, nm)}


def test_risky_package():
    pkg, folder = mod.load(F / "risky-app")
    found = audit_rules(pkg, folder, nm=True)
    for item in [
        ("scripts.pipe_to_shell", "scripts.setup"),
        ("scripts.rm_root", "scripts.clean"),
        ("scripts.sudo", "scripts.clean"),
        ("scripts.install_hook", "scripts.postinstall"),
        ("scripts.dev_runtime", "scripts.start"),
        ("version.unbounded", "dependencies.express"),
        ("version.unbounded", "dependencies.lodash"),
        ("version.unbounded", "dependencies.pg"),
        ("version.url", "dependencies.internal-lib"),
        ("deps.deprecated", "dependencies.request"),
        ("deps.dev_in_prod", "dependencies.typescript"),
        ("deps.dev_in_prod", "dependencies.@types/express"),
        ("deps.duplicate", "dependencies.zod"),
        ("lockfile.multiple", "lockfile"),
        ("engines.loose", "engines.node"),
        ("publish.not_private", "private"),
        ("node_modules.install_scripts", "node_modules/esbuild"),
    ]:
        assert item in found, item
    assert ("version.url", "dependencies.pinned-lib") not in found
    assert not any(w == "node_modules/@scope/helper" for _, w in found)


def test_clean_package():
    pkg, folder = mod.load(F / "clean-app")
    assert mod.audit(pkg, folder) == []


def test_missing_lockfile_and_engines(tmp_path):
    write(tmp_path, "package.json", json.dumps({"name": "x", "private": True}))
    pkg, folder = mod.load(tmp_path)
    found = {f.rule for f in mod.audit(pkg, folder)}
    assert {"lockfile.missing", "engines.missing"} <= found


def test_workspace_package_uses_root_lockfile(tmp_path):
    write(tmp_path, "pnpm-lock.yaml", "lockfileVersion: '9.0'\n")
    write(tmp_path, "packages/api/package.json", json.dumps({"name": "api", "private": True}))
    pkg, folder = mod.load(tmp_path / "packages" / "api")
    assert "lockfile.missing" not in {f.rule for f in mod.audit(pkg, folder)}


@pytest.mark.parametrize(
    "spec,rule",
    [
        ("*", "version.unbounded"),
        ("", "version.unbounded"),
        ("x", "version.unbounded"),
        ("latest", "version.unbounded"),
        (">=2.0.0", "version.unbounded"),
        ("git+https://github.com/o/r.git", "version.url"),
        ("https://example.com/pkg.tgz", "version.url"),
        ("o/r#main", "version.url"),
        ("^1.2.3", None),
        ("~1.2.3", None),
        (">=1.0.0 <2.0.0", None),
        ("1.2.3", None),
        ("workspace:*", None),
        ("npm:other@^1", None),
        ("file:../lib", None),
    ],
)
def test_version_problem(spec, rule):
    prob = mod.version_problem(spec)
    assert (prob[0] if prob else None) == rule


def test_audit_cli(tmp_path):
    assert run_script(SKILL, "audit_package_json.py", str(F / "clean-app")).returncode == 0
    r = run_script(SKILL, "audit_package_json.py", str(F / "risky-app"), "--json", "--ignore", "scripts")
    data = json.loads(r.stdout)
    assert r.returncode == 1
    assert not any(f["rule"].startswith("scripts") for f in data["packages"][0]["findings"])
    r = run_script(SKILL, "audit_package_json.py", str(F / "risky-app" / "package.json"), "--fail-on", "none")
    assert r.returncode == 0
    write(tmp_path, "package.json", "[1, 2]")
    assert run_script(SKILL, "audit_package_json.py", str(tmp_path)).returncode == 2
    assert run_script(SKILL, "audit_package_json.py", str(tmp_path / "nope")).returncode == 2


def test_triage_v2_groups():
    entries = tri.parse(json.loads((F / "npm-audit-v2.json").read_text()))
    by = {e["package"]: e for e in entries}
    assert by["lodash"]["action"] == "auto_fix" and by["lodash"]["direct"]
    assert by["semver"]["action"] == "major_upgrade" and by["semver"]["fix_target"] == "old-cli@3.0.0"
    assert by["ip"]["action"] == "no_fix"
    assert by["socks"]["root_causes"] == ["ip"] and by["socks"]["via"] == ["ip"]
    assert entries[0]["severity"] == "critical"  # sorted by severity
    plan = tri.plan(entries)
    assert plan["summary"]["critical"] == 2 and plan["total"] == 6


def test_triage_dev_only():
    entries = tri.parse(json.loads((F / "npm-audit-v2.json").read_text()))
    tri.mark_dev_only(entries, tri.parse(json.loads((F / "npm-audit-prod.json").read_text())))
    by = {e["package"]: e for e in entries}
    assert by["lodash"]["action"] == "auto_fix"
    assert by["ip"]["action"] == "dev_only" and by["ip"]["fix_action"] == "no_fix"


def test_triage_v1_format():
    entries = tri.parse(json.loads((F / "npm-audit-v1.json").read_text()))
    by = {e["package"]: e for e in entries}
    assert by["minimist"]["action"] == "auto_fix" and by["minimist"]["fix_target"] == "minimist@1.2.8"
    assert by["node-fetch"]["action"] == "no_fix" and by["node-fetch"]["severity"] == "high"
    assert not by["minimist"]["direct"] and by["node-fetch"]["direct"]


@pytest.mark.parametrize(
    "report",
    [{"error": {"code": "ENOLOCK", "summary": "requires a lockfile"}}, {"hello": 1}, [1, 2]],
)
def test_triage_rejects_bad_reports(report):
    with pytest.raises(ValueError):
        tri.parse(report)


def test_triage_cli(tmp_path):
    v2 = str(F / "npm-audit-v2.json")
    prod = str(F / "npm-audit-prod.json")
    r = run_script(SKILL, "triage_npm_audit.py", v2)
    assert r.returncode == 1 and "major_upgrade" in r.stdout and "no_fix" in r.stdout
    # with --prod only lodash (high) is a production issue -> still fails on high
    assert run_script(SKILL, "triage_npm_audit.py", v2, "--prod", prod).returncode == 1
    assert run_script(SKILL, "triage_npm_audit.py", v2, "--prod", prod, "--fail-on", "critical").returncode == 0
    r = run_script(SKILL, "triage_npm_audit.py", v2, "--json", "--min-severity", "high")
    data = json.loads(r.stdout)
    assert data["total"] == 3
    r = run_script(SKILL, "triage_npm_audit.py", "-", stdin=(F / "npm-audit-prod.json").read_text())
    assert r.returncode == 1
    write(tmp_path, "bad.json", "{not json")
    assert run_script(SKILL, "triage_npm_audit.py", str(tmp_path / "bad.json")).returncode == 2


def _lock(root):
    return json.dumps({"name": "x", "lockfileVersion": 3, "packages": {"": root}})


def test_lockfile_out_of_sync(tmp_path):
    pkg = {
        "name": "x",
        "private": True,
        "dependencies": {"zod": "^3.23.0", "pino": "^9.0.0"},
        "devDependencies": {"vitest": "^2.0.0"},
    }
    write(tmp_path, "package.json", json.dumps(pkg))
    write(
        tmp_path,
        "package-lock.json",
        _lock({"name": "x", "dependencies": {"zod": "^3.22.0", "express": "^4.19.0"}, "devDependencies": {}}),
    )
    pkg, folder = mod.load(tmp_path)
    drift = {f.where: f.message for f in mod.audit(pkg, folder) if f.rule == "lockfile.out_of_sync"}
    assert set(drift) == {
        "dependencies.zod",
        "dependencies.pino",
        "dependencies.express",
        "devDependencies.vitest",
    }
    assert "'^3.23.0' in package.json but '^3.22.0'" in drift["dependencies.zod"]
    assert "no longer in package.json" in drift["dependencies.express"]


def test_lockfile_in_sync_and_v1_are_quiet(tmp_path):
    deps = {"zod": "^3.23.0"}
    write(tmp_path, "package.json", json.dumps({"name": "x", "private": True, "dependencies": deps}))
    write(tmp_path, "package-lock.json", _lock({"name": "x", "dependencies": deps}))
    pkg, folder = mod.load(tmp_path)
    assert "lockfile.out_of_sync" not in {f.rule for f in mod.audit(pkg, folder)}
    write(tmp_path, "package-lock.json", json.dumps({"lockfileVersion": 1, "dependencies": {}}))
    assert "lockfile.out_of_sync" not in {f.rule for f in mod.audit(pkg, folder)}


def test_lockfile_conflict_markers_cli(tmp_path):
    write(tmp_path, "package.json", json.dumps({"name": "x", "private": True, "engines": {"node": ">=22"}}))
    write(tmp_path, "package-lock.json", '{\n<<<<<<< HEAD\n  "name": "x"\n')
    r = run_script(SKILL, "audit_package_json.py", str(tmp_path), "--json")
    assert r.returncode == 1
    rules = [f["rule"] for f in json.loads(r.stdout)["packages"][0]["findings"]]
    assert "lockfile.out_of_sync" in rules
