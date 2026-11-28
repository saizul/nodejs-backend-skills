---
name: package-json-audit
description: Audit a Node.js project's package.json and dependencies - missing or loose engines.node, missing, mixed or out-of-sync lockfiles (package-lock.json that would make npm ci fail), wildcard/latest/unbounded versions, git/URL dependencies on branches, curl|sh and sudo in npm scripts, postinstall hooks, nodemon/ts-node in start, dev tools and @types in dependencies, duplicates, deprecated packages (request, bull, csurf), accidental publishing, and installed packages that run install scripts - plus triage of `npm audit --json` (npm 7+ and npm 6/pnpm formats) into auto-fix, breaking upgrade, no-fix and dev-only groups. Use when the user asks to review package.json, fix npm audit warnings, harden the supply chain, prepare dependencies for production or CI, or asks "which of these vulnerabilities matter?".
license: MIT
compatibility: Python 3.8+ standard library only. Reads files; never runs npm or contacts a registry (you run npm audit).
metadata:
  author: Saizul Amin
  version: "0.1.0"
---

# package.json and dependency audit

Make dependency installs reproducible and safe, and turn a wall of `npm audit` output
into a short, ordered fix plan. Scripts are read-only; every `npm` command that changes
the lockfile is shown to the user first.

Paths below are relative to this skill's folder (in Claude Code: `${CLAUDE_SKILL_DIR}`).

## When to use

- "Review my package.json", "is this ready for production / CI?"
- `npm audit` shows many vulnerabilities and the user wants to know what to do
- Supply-chain hardening: lockfiles, install scripts, pinned versions, `npm ci`
- Before publishing a package (accidental `.env` or test files in the tarball)

## When not to use

- Vulnerabilities in the project's own code: `node-security-review`
- Container image CVEs (OS packages): use Trivy/Grype; base image choice is in `node-deploy`
- Choosing between libraries in depth: answer directly, this skill only flags risk

## Workflow

1. **Locate packages.** Monorepo? Run on the root and each workspace folder
   (`packages/*/package.json`). Note the package manager from the lockfile.
2. **Audit package.json (read-only).**
   ```bash
   python3 scripts/audit_package_json.py .                      # root package
   python3 scripts/audit_package_json.py . packages/* --json    # monorepo
   python3 scripts/audit_package_json.py . --node-modules        # + installed packages with install scripts
   ```
   Exit 1 = findings at or above `--fail-on` (default `medium`). Rule details and fixes:
   [references/package-json-rules.md](references/package-json-rules.md).
3. **Get the vulnerability report** (the user runs it, or you run it with permission; it
   contacts the registry):
   ```bash
   npm audit --json > audit.json
   npm audit --omit=dev --json > audit-prod.json
   # pnpm: pnpm audit --json > audit.json    yarn berry: yarn npm audit --json (not supported here)
   ```
4. **Triage.**
   ```bash
   python3 scripts/triage_npm_audit.py audit.json --prod audit-prod.json
   python3 scripts/triage_npm_audit.py audit.json --min-severity moderate --json
   ```
   Exit 1 when a non-dev package is at or above `--fail-on` (default `high`).
5. **Decide per group** (details in [references/npm-audit-triage.md](references/npm-audit-triage.md)):
   - `auto_fix`: propose `npm audit fix` (never `--force` without discussion), run tests.
   - `major_upgrade`: one branch per direct dependency; read its changelog/migration guide.
   - `no_fix`: is the vulnerable function reachable? Options: `overrides` to a patched
     transitive version, replace the package, or a documented accepted risk with a review date.
   - `dev_only`: lower priority, but CI runners hold secrets; do not ignore critical ones.
6. **Propose package.json edits** as a diff (engines, ranges, moved deps, `private`,
   `packageManager`) and the commands (`npm i -D typescript`, `npm ci`). Apply after approval.
7. **Verify**: `npm ci && npm test`, re-run both scripts, show before/after counts.

## Output

```
package.json audit: api - 2 high, 3 medium, 4 low
HIGH  lockfile.missing          commit package-lock.json, use npm ci in CI and Docker
HIGH  dependencies.lodash       'latest' -> "^4.17.21"
MED   dependencies.zod        '^3.23.0' in package.json, '^3.22.0' in the lockfile -> npm install, commit both
MED   scripts.start             nodemon in production -> "node dist/server.js"
LOW   dependencies.typescript   move to devDependencies

npm audit: 6 vulnerable (2 critical, 1 high) -> plan
1. npm audit fix                      fixes lodash (high, direct)
2. Upgrade old-cli 2 -> 3 (breaking)  fixes semver ReDoS
3. ip (critical, no fix, dev-only via socks): accept until <date>, track upstream
```
