import json

import pytest

from conftest import FIXTURES, SKILLS, load_script, rules, run_script, write

SKILL = "node-deploy"
SCRIPT = "deploy_check.py"
mod = load_script(SKILL, SCRIPT)
F = FIXTURES / SKILL


def test_naive_project():
    findings, _ = mod.scan(F / "naive")
    expected = {
        "docker.base_latest",
        "docker.root",
        "docker.secret_env",
        "docker.dev_deps",
        "docker.npm_install",
        "docker.npm_start",
        "docker.node_env",
        "docker.copy_before_install",
        "docker.add_url",
        "docker.no_healthcheck",
        "dockerignore.incomplete",
        "systemd.root",
        "systemd.secret_env",
        "systemd.no_restart",
        "systemd.hardening",
        "systemd.npm_start",
        "pm2.watch",
        "pm2.no_kill_timeout",
        "pm2.npm_script",
        "pm2.no_wait_ready",
        "app.listen_localhost",
        "app.no_health",
        "app.sigterm_no_close",
    }
    assert expected <= rules(findings)
    assert "app.no_sigterm" not in rules(findings)


def test_good_project_and_assets_are_clean():
    assert mod.scan(F / "good")[0] == []
    asset_findings = mod.scan(SKILLS / SKILL / "assets")[0]
    # the assets folder has no server entry point, so only file-level checks apply
    assert asset_findings == []


def test_secret_values_never_printed():
    r = run_script(SKILL, SCRIPT, str(F / "naive"), "--json")
    assert "not-a-real-token-value" not in r.stdout and "not-a-real-password" not in r.stdout


def test_dockerfile_instructions_join_continuations(tmp_path):
    p = write(
        tmp_path, "Dockerfile", "FROM node:22-slim\n# comment\nRUN apt-get update \\\n  && apt-get install -y tini\n"
    )
    assert mod.dockerfile_instructions(p.read_text()) == [
        (1, "FROM", "node:22-slim"),
        (3, "RUN", "apt-get update    && apt-get install -y tini"),
    ]


@pytest.mark.parametrize(
    "dockerfile,rule,present",
    [
        ('FROM node:22\nUSER node\nCMD ["node","a.js"]\n', "docker.base_full", True),
        ('FROM node:22-alpine\nUSER node\nCMD ["node","a.js"]\n', "docker.base_full", False),
        ('FROM node:22-slim\nUSER root\nCMD ["node","a.js"]\n', "docker.root", True),
        ('FROM gcr.io/distroless/nodejs22-debian12:nonroot\nCMD ["a.js"]\n', "docker.root", False),
        (
            'FROM node:22-slim AS b\nRUN npm ci\nFROM node:22-slim\nUSER node\nCMD ["node","a.js"]\n',
            "docker.dev_deps",
            False,
        ),
        ('FROM node:22-slim\nRUN npm ci\nUSER node\nCMD ["node","a.js"]\n', "docker.dev_deps", True),
        ('FROM node:22-slim\nRUN npm ci --omit=dev\nUSER node\nCMD ["node","a.js"]\n', "docker.dev_deps", False),
        ("FROM node:22-slim\nUSER node\nCMD node a.js\n", "docker.shell_form", True),
        ('FROM node:22-slim\nUSER node\nCMD ["npm", "start"]\n', "docker.npm_start", True),
        ('FROM node:latest\nUSER node\nCMD ["node","a.js"]\n', "docker.base_latest", True),
        ('FROM node:22-slim\nARG NPM_TOKEN\nUSER node\nCMD ["node","a.js"]\n', "docker.secret_env", False),
    ],
)
def test_dockerfile_rules(tmp_path, dockerfile, rule, present):
    write(tmp_path, "Dockerfile", dockerfile)
    write(tmp_path, ".dockerignore", "node_modules\n.env\n.git\n")
    assert (rule in rules(mod.check_dockerfile(tmp_path / "Dockerfile", "Dockerfile"))) is present


def test_missing_dockerignore(tmp_path):
    write(tmp_path, "Dockerfile", 'FROM node:22-slim\nUSER node\nCMD ["node","a.js"]\n')
    assert "dockerignore.missing" in rules(mod.scan(tmp_path)[0])


def test_sigterm_and_libraries(tmp_path):
    write(tmp_path, "src/s.js", "app.listen(3000);\napp.get('/healthz', h);\n")
    assert "app.no_sigterm" in rules(mod.scan(tmp_path)[0])
    write(tmp_path, "src/t.js", "import closeWithGrace from 'close-with-grace';\n")
    assert "app.no_sigterm" not in rules(mod.scan(tmp_path)[0])


def test_listen_localhost_only_when_containerised(tmp_path):
    write(
        tmp_path,
        "src/s.js",
        "server.listen(3000, 'localhost');\napp.get('/healthz', h);\nprocess.on('SIGTERM', () => server.close());\n",
    )
    assert "app.listen_localhost" not in rules(mod.scan(tmp_path)[0])
    write(tmp_path, "Dockerfile", 'FROM node:22-slim\nUSER node\nCMD ["node","src/s.js"]\n')
    assert "app.listen_localhost" in rules(mod.scan(tmp_path)[0])


def test_cli(tmp_path):
    r = run_script(SKILL, SCRIPT, str(F / "naive"), "--json")
    assert r.returncode == 1 and json.loads(r.stdout)["summary"]["high"] == 5
    assert run_script(SKILL, SCRIPT, str(F / "good")).returncode == 0
    assert run_script(SKILL, SCRIPT, str(tmp_path / "nope")).returncode == 2
