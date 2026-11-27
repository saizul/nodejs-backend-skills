import json

import pytest

from conftest import FIXTURES, load_script, run_script, write

SKILL = "env-config"
SCRIPT = "env_check.py"
mod = load_script(SKILL, SCRIPT)
F = FIXTURES / SKILL
DRIFT = F / "drifted-app"
TIDY = F / "tidy-app"


def check(app, env=None, allow=()):
    sources = mod.iter_sources([str(app)], mod.DEFAULT_EXCLUDES)
    prisma = list(app.rglob("*.prisma"))
    return mod.check(sources, app / ".env.example", env, app / "gitignore.fixture", set(allow), prisma)


def msgs(findings, rule):
    return [f.message for f in findings if f.rule == rule]


def test_drifted_app():
    fs = check(DRIFT, DRIFT / ".env")
    undocumented = {m.split()[0] for m in msgs(fs, "env.undocumented")}
    assert {"SMTP_HOST", "JWT_SECRET", "FEATURE_1", "FEATURE_5", "DIRECT_DATABASE_URL", "awsRegion"} <= undocumented
    assert not undocumented & {"PORT", "REDIS_URL", "NODE_ENV", "DATABASE_URL"}
    assert any("OLD_FEATURE_FLAG" in m for m in msgs(fs, "env.unused"))
    otel = [f for f in fs if f.rule == "env.unused" and "OTEL_" in f.message]
    assert otel and otel[0].severity == "info"
    assert any("STRIPE_SECRET_KEY" in m for m in msgs(fs, "env.example_secret"))
    assert not any("DATABASE_URL" in m for m in msgs(fs, "env.example_secret"))
    assert msgs(fs, "env.file_not_ignored")
    assert any("JWT_SECRET" in m for m in msgs(fs, "env.default_secret"))
    assert any("PORT" in m for m in msgs(fs, "env.duplicate_key"))
    assert any("LOCAL_ONLY" in m for m in msgs(fs, "env.extra_in_env"))
    assert msgs(fs, "env.no_validation") and msgs(fs, "env.scattered")
    assert any("awsRegion" in m for m in msgs(fs, "env.name_format"))


def test_tidy_app_is_clean():
    assert check(TIDY, TIDY / ".env") == []


def test_values_never_printed():
    r = run_script(
        SKILL,
        SCRIPT,
        str(DRIFT),
        "--env",
        str(DRIFT / ".env"),
        "--gitignore",
        str(DRIFT / "gitignore.fixture"),
        "--json",
    )
    assert "not-a-placeholder-value-123" not in r.stdout
    assert "dev-secret-do-not-use" not in r.stdout
    assert r.returncode == 1


def test_required_missing_from_env(tmp_path):
    write(tmp_path, ".env.example", "DATABASE_URL=\nPORT=3000\n")
    write(tmp_path, ".env", "PORT=4000\n")
    write(tmp_path, "src/a.js", "const { DATABASE_URL, PORT } = process.env;")
    fs = check(tmp_path, tmp_path / ".env")
    assert [f.message for f in fs if f.rule == "env.missing_in_env"] == [
        "DATABASE_URL is required (empty in the example) but not set in .env"
    ]


@pytest.mark.parametrize(
    "code,name",
    [
        ("process.env['API_URL']", "API_URL"),
        ("process.env?.API_URL", "API_URL"),
        ("import.meta.env.API_URL", "API_URL"),
        ("Bun.env.API_URL", "API_URL"),
        ("Deno.env.get('API_URL')", "API_URL"),
        ("this.configService.get<string>('API_URL')", "API_URL"),
        ("const { API_URL = 'x', OTHER: o } = process.env;", "API_URL"),
        ("cleanEnv(process.env, {\n  API_URL: url(),\n})", "API_URL"),
    ],
)
def test_usage_patterns(tmp_path, code, name):
    write(tmp_path, "a.ts", code)
    uses = mod.find_usages(mod.iter_sources([str(tmp_path)], mod.DEFAULT_EXCLUDES))
    assert name in uses


def test_comments_ignored(tmp_path):
    write(tmp_path, "a.js", "// process.env.COMMENTED\n/* process.env.BLOCK */\n")
    assert mod.find_usages(mod.iter_sources([str(tmp_path)], mod.DEFAULT_EXCLUDES)) == {}


def test_parse_dotenv():
    vals, lines, dups = mod.parse_dotenv('export A=1\nB="two words"\nC=x # note\n# D=4\nA=5\nE=\n')
    assert vals == {"A": "5", "B": "two words", "C": "x", "E": ""}
    assert lines["B"] == 2 and dups == [("A", 5)]


@pytest.mark.parametrize(
    "gitignore,name,ignored",
    [
        (".env\n", ".env", True),
        (".env*\n!.env.example\n", ".env.example", False),
        (".env*\n", ".env.example", True),
        ("*.env\n", ".env", True),
        ("/.env\n", ".env", True),
        ("node_modules\n", ".env", False),
    ],
)
def test_gitignore(tmp_path, gitignore, name, ignored):
    write(tmp_path, ".gitignore", gitignore)
    assert mod.gitignore_ignores(tmp_path / ".gitignore", name) is ignored


def test_default_gitignore_discovery(tmp_path):
    write(tmp_path, ".gitignore", "node_modules\n")
    write(tmp_path, ".env", "A=1\n")
    write(tmp_path, ".env.example", "A=\n")
    write(tmp_path, "a.js", "process.env.A")
    r = run_script(SKILL, SCRIPT, str(tmp_path), "--json")
    assert any(f["rule"] == "env.file_not_ignored" for f in json.loads(r.stdout)["findings"])


def test_cli(tmp_path):
    assert (
        run_script(
            SKILL, SCRIPT, str(TIDY), "--env", str(TIDY / ".env"), "--gitignore", str(TIDY / "gitignore.fixture")
        ).returncode
        == 0
    )
    r = run_script(SKILL, SCRIPT, str(DRIFT), "--list")
    assert r.returncode == 0 and "SMTP_HOST" in r.stdout
    r = run_script(SKILL, SCRIPT, str(DRIFT), "--json", "--allow", "SMTP_HOST", "--ignore", "env.undocumented")
    data = json.loads(r.stdout)
    assert not any(f["rule"] == "env.undocumented" for f in data["findings"])
    write(tmp_path, "src/a.js", "process.env.X")
    r = run_script(SKILL, SCRIPT, str(tmp_path), "--json")
    assert any(f["rule"] == "env.no_example" for f in json.loads(r.stdout)["findings"])
    assert run_script(SKILL, SCRIPT, str(tmp_path), "--example", str(tmp_path / "nope")).returncode == 2
