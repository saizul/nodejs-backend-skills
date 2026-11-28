# nodejs-backend-skills

[![CI](https://github.com/saizul/nodejs-backend-skills/actions/workflows/ci.yml/badge.svg)](https://github.com/saizul/nodejs-backend-skills/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/saizul/nodejs-backend-skills?sort=semver)](https://github.com/saizul/nodejs-backend-skills/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Stars](https://img.shields.io/github/stars/saizul/nodejs-backend-skills?style=social)](https://github.com/saizul/nodejs-backend-skills/stargazers)

**Agent Skills that help Claude Code and Codex build secure, observable Node.js backends (Express, Fastify, NestJS, Hono), with tested scanners that read your code instead of guessing.**

Eight skills for the things every Node.js API needs before production: a security review,
a sane `package.json` and `npm audit` plan, consistent error handling, structured logs and
traces, validated configuration, measured performance, reliable background jobs and a
deployment that survives restarts. Every skill ships a standard-library-only Python
script that works offline on your source tree, so findings come with file and line numbers.

- **Deterministic checks.** Scanners for JS/TS source, `package.json`, `npm audit --json`,
  `.env.example`, autocannon results, Dockerfiles, PM2 and systemd files. Text or JSON
  output, CI-friendly exit codes, `// nodeskills-ignore <rule>` for accepted risks.
- **Safe by default.** Read-only, no network, no Node.js required to run them. Secret
  values are never printed, only where they are.
- **Framework-aware.** Express 4 vs 5 async errors, Fastify's default localhost bind,
  NestJS shutdown hooks, Hono's `secureHeaders`, pino's argument order, BullMQ's
  `maxRetriesPerRequest: null`.
- **Templates you can paste.** `errors.ts` (RFC 9457 problem details), `logger.ts` (pino +
  request ids), `instrumentation.mjs` (OpenTelemetry), `env.ts` (zod), `jobs.ts` (BullMQ),
  `lifecycle.mjs` (health + graceful shutdown), Dockerfile, PM2 and systemd units.
- **Tested.** 160+ tests with fixture projects (vulnerable and clean apps, npm audit
  reports, autocannon runs), run on Python 3.11-3.13 in CI.

## Skills

| Skill | What it does | Try asking |
| --- | --- | --- |
| [node-security-review](skills/node-security-review/SKILL.md) | Scans JS/TS for eval/`new Function`, `exec` with template strings, path traversal, SQL built with `${}`, `jwt.verify` without `algorithms`, cookies without `httpOnly`/`secure`, hard-coded secrets, disabled TLS, open redirects, mass assignment, missing helmet/rate limiting; manual checklist and framework hardening | "Security-review this Express API before launch" |
| [package-json-audit](skills/package-json-audit/SKILL.md) | Checks engines, missing or stale lockfiles, `*`/`latest` versions, git deps, `curl \| sh` and postinstall scripts, dev tools in dependencies; triages `npm audit --json` into auto-fix, breaking upgrade, no-fix and dev-only | "npm audit shows 37 vulnerabilities, which ones matter?" |
| [error-handling-patterns](skills/error-handling-patterns/SKILL.md) | Central handlers returning `application/problem+json`, typed errors, process handlers; finds empty catches, Express 4 async handlers that hang, uncaughtException handlers that never exit | "Requests hang when the database throws" |
| [logging-and-tracing](skills/logging-and-tracing/SKILL.md) | pino with redaction and request ids, OpenTelemetry via `--import`; finds tokens in logs, `logger.error('msg', err)` that pino drops, console.*, late OTel init | "Set up structured logging and tracing for our Fastify API" |
| [env-config](skills/env-config/SKILL.md) | zod-validated config, `.env` hygiene; compares `.env.example` with every `process.env` read (plus NestJS ConfigService, Prisma `env()`), flags secrets in the example and default secrets | "Which env vars does this app need, and is our .env.example right?" |
| [api-performance](skills/api-performance/SKILL.md) | autocannon load tests, summary with baseline comparison and budgets, event loop monitoring, `--cpu-prof`/clinic/0x workflow and the usual fixes | "Did this PR make GET /products slower?" |
| [background-jobs](skills/background-jobs/SKILL.md) | BullMQ retries/backoff, idempotency, outbox, schedulers, graceful worker shutdown; finds missing connections, listeners, retention and `close()` | "Move order emails to a queue so they are never sent twice" |
| [node-deploy](skills/node-deploy/SKILL.md) | Multi-stage Dockerfile, PM2, systemd, health/readiness and graceful shutdown; checks images run as root, `npm start` CMDs, secrets in ENV, missing SIGTERM handling | "Dockerize this NestJS app and stop the 502s during deploys" |

## Install

### Claude Code: plugin marketplace (recommended)

```text
/plugin marketplace add saizul/nodejs-backend-skills
/plugin install nodejs-backend-skills@nodejs-backend-skills
```

Or from your shell:

```bash
claude plugin marketplace add saizul/nodejs-backend-skills
claude plugin install nodejs-backend-skills@nodejs-backend-skills
```

Plugin skills are namespaced, e.g. `/nodejs-backend-skills:node-security-review`. Claude
also picks them up automatically when your request matches a skill's description. Update
later with `/plugin marketplace update nodejs-backend-skills`.

### Claude Code: copy the skills

```bash
git clone https://github.com/saizul/nodejs-backend-skills.git
# all projects (personal skills)
mkdir -p ~/.claude/skills && cp -r nodejs-backend-skills/skills/* ~/.claude/skills/
# or just one project
mkdir -p .claude/skills && cp -r nodejs-backend-skills/skills/node-security-review .claude/skills/
```

Each release also has one zip per skill and an all-skills zip under
[Releases](https://github.com/saizul/nodejs-backend-skills/releases).

### Codex CLI

Codex reads skills from `~/.agents/skills` (all repositories) and `.agents/skills` in a
repository (from the current directory up to the repository root):

```bash
git clone https://github.com/saizul/nodejs-backend-skills.git
mkdir -p ~/.agents/skills && cp -r nodejs-backend-skills/skills/* ~/.agents/skills/
# or per repository
mkdir -p .agents/skills && cp -r nodejs-backend-skills/skills/env-config .agents/skills/
```

Codex also ships a `$skill-installer` skill that can install skills from a GitHub
repository; ask it to install from `saizul/nodejs-backend-skills`. Skill locations and the
installer are described in the [Codex skills documentation](https://developers.openai.com/codex/skills);
check it if your Codex version behaves differently. [AGENTS.md](AGENTS.md) explains how
Codex and other agents should use these skills.

### Any other agent

The skills follow the open [Agent Skills format](https://agentskills.io/specification):
a folder with `SKILL.md` (YAML frontmatter + instructions), `scripts/`, `references/` and
`assets/`. Point your agent at the folder, or run the scripts yourself; every script has `--help`.

## Usage examples

```text
> We launch the API next week. Anything dangerous in src/?
  (Runs scan_node_security.py: exec(`convert ${req.query.file}`) and a path.join with
   req.params in the download route, jwt.verify without algorithms, a session cookie
   without secure. Proposes execFile + allow-list, a base-dir check, { algorithms: ['HS256'] },
   then walks the manual checklist: one IDOR on GET /orders/:id.)

> Half our requests hang when Postgres restarts.
  (check_error_handling.py finds Express 4 with 14 async handlers and no wrapper;
   suggests express-async-errors now and Express 5 later, adds the problem+json handler.)

> Our logs have bearer tokens in them.
  (check_logging.py points at logger.info({ headers: req.headers }) and a missing redact
   config; adds redact paths and tells you to rotate the tokens and restrict the old logs.)
```

Run the scripts directly too:

```bash
python3 skills/node-security-review/scripts/scan_node_security.py src --fail-on high
python3 skills/package-json-audit/scripts/audit_package_json.py . --node-modules
npm audit --json > audit.json && python3 skills/package-json-audit/scripts/triage_npm_audit.py audit.json
python3 skills/error-handling-patterns/scripts/check_error_handling.py src
python3 skills/logging-and-tracing/scripts/check_logging.py src --json
python3 skills/env-config/scripts/env_check.py . --env .env
python3 skills/api-performance/scripts/autocannon_summary.py after.json --baseline before.json --markdown
python3 skills/background-jobs/scripts/check_bullmq.py src
python3 skills/node-deploy/scripts/deploy_check.py .
```

## How skills work

At startup the agent loads only each skill's `name` and `description` (about 100 tokens
each). When your request matches a description, it reads that skill's `SKILL.md`: the
workflow, decision points and safety rules. Longer material lives in `references/` and is
read only when a step needs it; `assets/` holds files to copy (templates, configs).
Scripts run as normal commands, so their output is exact and repeatable.

```
skills/<skill-name>/
  SKILL.md          frontmatter (name, description) + workflow
  scripts/          standalone Python 3 helpers (stdlib only, --help, --json)
  references/       rules, checklists, framework snippets
  assets/           templates to copy (errors.ts, logger.ts, Dockerfile, ...)
```

## FAQ

**Do I need Python? My project is Node.js.**
Python 3.8+ is preinstalled on macOS and most Linux distributions and CI images. The
scripts read your files as text; they never run your code, `npm` or Node.js.

**Is the security scanner a replacement for Semgrep or CodeQL?**
No. It is a fast, opinionated first pass for the mistakes that show up again and again in
Node.js APIs, with fixes the agent can apply. It reads one call at a time, not data flow
across files. For regulated systems, add a full SAST tool and a pentest.

**TypeScript, ESM, CommonJS?**
All of them: `.js .mjs .cjs .ts .mts .cts .jsx .tsx`. `node_modules`, `dist`, `build`,
`coverage` and test files are skipped by default.

**Does anything leave my machine?**
No. No network calls, no telemetry. You run `npm audit` and `autocannon` yourself and
feed the JSON in.

**False positive?**
Add `// nodeskills-ignore <rule-id>` with a reason on or above the line, use `--ignore
<rule-prefix>`, or open an issue with a minimal snippet.

## Roadmap

Ideas for new skills (great first contributions; see [CONTRIBUTING.md](CONTRIBUTING.md)):

- `api-input-validation` - zod/TypeBox/class-validator schemas at the edge, with a scanner for unvalidated `req.body`
- `auth-sessions-jwt` - login, refresh rotation, password reset and session fixation, end to end
- `database-access` - pg/Prisma/Drizzle pools, transactions, migrations, N+1 detection from query logs
- `caching-redis` - cache-aside, TTLs, stampede protection, invalidation
- `api-testing` - supertest/`fastify.inject`/Vitest patterns, testcontainers for Postgres and Redis
- `websocket-realtime` - ws/Socket.IO scaling, auth, backpressure
- `file-uploads` - multipart limits, S3 presigned URLs, virus scanning
- `node-upgrade` - moving between Node LTS majors (deprecations, flags, native modules)

## Contributing

Contributions are welcome: new rules, new skills, fixture snippets from real projects
(redacted), fixes for false positives and better docs. Read [CONTRIBUTING.md](CONTRIBUTING.md)
for the skill template, the quality bar and how to run the validator and tests:

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python tools/validate_skills.py && ruff check . && ruff format --check . && pytest
```

Please follow the [Code of Conduct](CODE_OF_CONDUCT.md) and report security issues
privately as described in [SECURITY.md](SECURITY.md).

Node.js is a trademark of the OpenJS Foundation. This project is independent and not
affiliated with the OpenJS Foundation or the framework projects it mentions.

## License

[MIT](LICENSE) (c) Saizul Amin
