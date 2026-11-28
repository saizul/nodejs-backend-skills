# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- `package-json-audit`: `audit_package_json.py` reports `lockfile.out_of_sync` (medium)
  when the root entry of a v2/v3 `package-lock.json` lists different ranges than
  `package.json` (added, removed or changed dependencies), or the lockfile is not valid
  JSON, so a stale lockfile is caught before `npm ci` fails in CI or Docker.

## [0.1.0] - 2026-11-27

### Added

- `node-security-review`: `scan_node_security.py` (eval/new Function, child_process
  injection, path traversal, SQL injection, JWT algorithms/none/ignoreExpiration, cookie
  and session flags, hard-coded secrets, TLS verification, CORS with credentials, weak
  randomness and hashes, open redirects, mass assignment, prototype pollution, stack
  leaks, missing security headers and rate limiting), manual checklist and Express,
  Fastify, NestJS and Hono hardening snippets.
- `package-json-audit`: `audit_package_json.py` (engines, lockfiles, unbounded and URL
  versions, dangerous and install scripts, dev tools in dependencies, deprecated packages,
  publishing safety, installed packages with install scripts) and `triage_npm_audit.py`
  (npm 7+ and npm 6/pnpm reports into auto-fix, major upgrade, no-fix and dev-only groups).
- `error-handling-patterns`: `check_error_handling.py`, `errors.ts` with RFC 9457 problem
  details, central handlers for Express 4/5, Fastify, NestJS and Hono.
- `logging-and-tracing`: `check_logging.py`, pino `logger.ts` with redaction and request
  ids, OpenTelemetry `instrumentation.mjs`, checklist.
- `env-config`: `env_check.py` comparing `.env.example` with code usage, zod `env.ts`,
  `.env.example` template and hygiene guide.
- `api-performance`: `autocannon_summary.py` (summary, baseline comparison, budgets,
  Markdown), event loop monitor and a profiling workflow.
- `background-jobs`: `check_bullmq.py`, BullMQ `jobs.ts` template and patterns for
  retries, idempotency, outbox, schedulers and shutdown.
- `node-deploy`: `deploy_check.py` (Dockerfile, .dockerignore, PM2, systemd, lifecycle
  code), Dockerfile, `.dockerignore`, PM2 ecosystem, systemd unit and `lifecycle.mjs`.
- Claude Code plugin marketplace manifest, `tools/validate_skills.py`, CI and release workflows.

[Unreleased]: https://github.com/saizul/nodejs-backend-skills/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/saizul/nodejs-backend-skills/releases/tag/v0.1.0
