# Contributing to nodejs-backend-skills

Thank you for helping! New rules, new skills, false-positive fixes, fixture snippets from
real projects (redacted) and clearer docs are all welcome.

- [Ways to contribute](#ways-to-contribute)
- [Good first issues](#good-first-issues)
- [Development setup](#development-setup)
- [Repository layout](#repository-layout)
- [Write a new skill](#write-a-new-skill)
- [Quality bar](#quality-bar)
- [Pull request process](#pull-request-process)

## Ways to contribute

| Size | Idea |
| --- | --- |
| 10 minutes | Fix a typo, clarify a workflow step, add a framework snippet to a reference |
| 30 minutes | Add a fixture that shows a false positive or a missed finding |
| 1-2 hours | Add a rule to an existing script (see below) |
| Half a day | Write a new skill from the template |

Comment on an issue before you start so nobody else picks the same one.

## Good first issues

Each of these is self-contained and touches one script and its test file.

1. **node-security-review: `xml.external_entities`.** Flag `libxmljs` `parseXml(..., { noent: true })`
   and `xml2js`-style parsers configured to resolve entities (XXE).
2. **node-security-review: `ssrf.user_url`.** Flag `fetch(`/`axios.get(`/`got(` whose first
   argument contains `req.query`/`req.body` (medium), with a fixture and an allow-list example.
3. **node-security-review: `--baseline` file.** Accept a JSON file of accepted findings
   (rule + file + line hash) and report only new ones, for gradual adoption in CI.
4. **package-json-audit: `.npmrc` checks.** Report `ignore-scripts=false` overrides,
   registry URLs over `http://`, and tokens written literally (value hidden).
5. **package-json-audit: `overrides` drift.** Report `overrides`/`resolutions` entries for
   packages that are no longer in the dependency tree (needs the lockfile).
6. **error-handling-patterns: stream errors.** Flag `.pipe(` chains without
   `stream.pipeline` or an `'error'` listener on the source.
7. **logging-and-tracing: winston support.** Detect `winston.createLogger` without
   `format.errors({ stack: true })` and add fixtures.
8. **env-config: `docker-compose.yml` environment.** Read `environment:` keys from Compose
   files (text parsing is fine) and report variables the code reads that Compose never sets.
9. **api-performance: k6 summary input.** Accept `k6 run --summary-export` JSON in
   `autocannon_summary.py` (map `http_req_duration` percentiles and `http_reqs` rate).
10. **background-jobs: NestJS `@nestjs/bullmq`.** Recognise `BullModule.registerQueue`
    options and `WorkerHost` processors so the project-level checks understand Nest apps.
11. **node-deploy: Compose checks.** Flag services without `restart:`, without
    `stop_grace_period` when the app's shutdown is longer than 10 s, and ports bound to `0.0.0.0` for databases.
12. **New skill: `api-input-validation`** (see the roadmap in the README).

## Development setup

```bash
git clone https://github.com/saizul/nodejs-backend-skills.git
cd nodejs-backend-skills
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt

python tools/validate_skills.py   # SKILL.md frontmatter, sections, links, assets, marketplace listing
ruff check . && ruff format --check .
pytest
```

To try your changes in Claude Code, either copy a skill to `~/.claude/skills/` or add your
checkout as a local marketplace:

```bash
claude plugin marketplace add ./nodejs-backend-skills
claude plugin install nodejs-backend-skills@nodejs-backend-skills
```

For Codex, copy the skill folder to `~/.agents/skills/`.

## Repository layout

```
.claude-plugin/
  marketplace.json      marketplace + plugin entry listing every skill
  plugin.json           plugin manifest (name, version, author)
skills/<name>/
  SKILL.md              frontmatter + workflow (the part agents read)
  scripts/*.py          standalone helpers, Python 3.8+ stdlib only
  references/*.md       detail loaded on demand
  assets/               templates to copy (TypeScript, Dockerfile, units)
templates/skill/        copy this to start a new skill
tests/
  test_<skill>.py       one test module per skill
  fixtures/<skill>/     small fixture projects (bad and clean), audit reports, results
tools/validate_skills.py
```

## Write a new skill

1. Open a "New skill proposal" issue first so we can agree on scope.
2. Copy the template:
   ```bash
   cp -r templates/skill skills/my-skill
   mv skills/my-skill/scripts/your_script.py skills/my-skill/scripts/my_check.py
   ```
3. Edit `SKILL.md`:
   - `name` equals the folder name: lowercase letters, digits, single hyphens, max 64 chars.
   - `description` (max 1024 chars) says **what** it does with concrete keywords and **when**
     to use it, starting the second part with "Use when ...". This text decides whether
     the agent picks the skill, so list the phrases and error messages users actually type.
   - Required sections: `## When to use`, `## When not to use`, `## Workflow`, `## Output`.
   - Workflow steps are imperative and numbered, with exact commands, decision points and
     the point where the agent must ask before changing anything.
   - Keep it under 400 lines; move tables, snippets and long configs to `references/`.
4. Write the script: `argparse` with a useful `--help`, `--json` output, exit codes
   0 (ok) / 1 (findings) / 2 (error), read-only, no network, never print secret values.
   For JS/TS scanning, copy the helper block (`strip_comments`, `call_args`, `Source`,
   `iter_sources`, `report`) from an existing scanner.
5. Add `tests/test_my_skill.py` with fixtures in `tests/fixtures/my-skill/`. Cover a bad
   project, a clean project with no findings, edge cases (comments, strings, suppressions)
   and the CLI exit codes.
6. Add the skill to `.claude-plugin/marketplace.json` (`plugins[0].skills`), the README
   skills table, the table in `AGENTS.md`, the bug report dropdown and `CHANGELOG.md`
   under "Unreleased".
7. Run the validator, ruff and pytest.

## Quality bar

- **Grounded in real code.** Every rule has a fixture that looks like code people write,
  and the fix in the message works for the current major versions of the framework.
- **Safety first.** A skill must never tell the agent to run installs, load tests, deploys
  or edits without showing the change and getting confirmation.
- **Deterministic where it matters.** If a step is "find every X in the codebase", write a
  script and test it instead of relying on the model reading hundreds of files.
- **Low false positives.** If a rule is often wrong, make it `info` or drop it, and
  document known false positives in the skill's references.
- **Fake secrets only.** Use values like `not-a-real-secret-value`; never realistic key
  formats in fixtures.

## Pull request process

1. Fork, create a branch, make focused commits.
2. Make sure CI passes locally (validator, ruff, pytest).
3. Fill in the pull request template.
4. A maintainer reviews within a few days. Small, focused pull requests are merged fastest.

By contributing you agree that your contributions are licensed under the MIT License.
