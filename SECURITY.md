# Security Policy

## Supported versions

| Version | Supported |
| --- | --- |
| 0.1.x | yes |

## What counts as a vulnerability

These skills are run by AI agents on real backend projects, so unsafe guidance is
treated like a code vulnerability:

- A script that prints a secret value (from source, `.env` files, Dockerfiles, systemd
  units, logs) instead of only its location
- A script that writes files, makes network calls, or executes the code it scans
- Command or code injection: crafted source files, `package.json`, audit reports or
  autocannon results that make a script execute something
- A `SKILL.md` workflow that tells the agent to install packages, run load tests,
  deploy, or edit code without asking the user first
- Security advice that is wrong in a way that leaves users exposed, e.g. a snippet that
  verifies JWTs without pinning the algorithm, or a "safe" path check that can be bypassed

A rule that misses a problem (false negative) is a normal bug: please open an issue.

## Reporting

Please **do not** open a public issue. Use
[GitHub private vulnerability reporting](https://github.com/saizul/nodejs-backend-skills/security/advisories/new)
with the affected skill, version, impact and steps to reproduce. Remove real code,
hostnames and secrets from examples.

You will get an answer within 5 working days. Fixes are released as soon as possible and
credited in the changelog unless you prefer otherwise.

Vulnerabilities in Node.js or the frameworks themselves should go to those projects.
