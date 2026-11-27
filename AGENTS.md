# AGENTS.md

Guidance for Codex CLI and other coding agents that use or work on this repository.

## Using the skills

The skills live in `skills/<name>/SKILL.md` and follow the Agent Skills format. Codex
discovers them when they are copied to `~/.agents/skills/` or `.agents/skills/` (see
README "Install"). If you are reading this file inside the repository instead:

1. Pick the skill whose `description` matches the user's request:

   | Request is about | Skill |
   | --- | --- |
   | security review, hardening, JWT, cookies, injection, helmet, rate limits | `node-security-review` |
   | package.json, lockfiles, npm scripts, `npm audit` results, supply chain | `package-json-audit` |
   | hanging requests, try/catch, async errors, problem+json, process handlers | `error-handling-patterns` |
   | logging, pino, request ids, OpenTelemetry, tokens in logs | `logging-and-tracing` |
   | `.env`, `.env.example`, `process.env`, zod config, secrets in config | `env-config` |
   | slow endpoints, load tests, autocannon, profiling, event loop lag | `api-performance` |
   | queues, BullMQ, retries, idempotency, cron/schedules, workers | `background-jobs` |
   | Docker, PM2, systemd, health checks, graceful shutdown, deploy 502s | `node-deploy` |

2. Read that `SKILL.md` completely and follow its Workflow section in order.
3. Paths such as `scripts/x.py`, `references/y.md` and `assets/z.ts` are relative to the
   skill folder. `${CLAUDE_SKILL_DIR}` in the text means that folder; Codex does not expand it.
4. Read files in `references/` only when a workflow step points to them.

## Safety rules (apply to every skill)

- The scripts are read-only, offline and never execute the user's code. Commands that
  change things (`npm audit fix`, `npm install`, `docker build`, load tests, deploys) are
  shown to the user first and run only with their approval.
- Load tests (autocannon) only against servers the user owns and names; never production
  without explicit approval.
- Never print, paste or commit secrets: `.env` contents, tokens, passwords, private keys,
  connection strings with passwords. The scripts hide values; keep it that way in summaries.
- When a secret is found in code, logs, images or git history, tell the user to rotate it;
  moving or deleting it is not enough.
- Propose code changes as diffs and wait for confirmation before editing.

## Working on this repository

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python tools/validate_skills.py   # frontmatter, sections, links, assets, marketplace listing
ruff check . && ruff format --check .
pytest
```

- Scripts: Python 3.8+ standard library only, `#!/usr/bin/env python3`, `argparse` with
  `--help`, `--json` where output is structured, exit 0/1/2 (ok / findings / error).
- Scripts stay standalone (one file each, no shared module) so a single skill folder can
  be copied on its own. The JS/TS scanners share the same small helper block (comment
  stripping, file walking, reporting); keep copies in sync when you change it.
- Every script needs tests in `tests/test_<skill_with_underscores>.py` with fixtures in
  `tests/fixtures/<skill>/` (a bad project and a clean one at minimum). Use `example.com`
  and obviously fake secrets that secret scanners do not match.
- Keep each `SKILL.md` under 400 lines; move detail to `references/`.
- A new skill must be added to `.claude-plugin/marketplace.json` (`plugins[0].skills`), the
  README table, the table above and `CHANGELOG.md`. The validator enforces the manifest.
