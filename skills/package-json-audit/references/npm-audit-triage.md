# npm audit triage

## Reading the npm 7+ report

- `vulnerabilities.<pkg>.via`: objects are advisories on this package; strings name the
  vulnerable dependency it pulls in. The script follows strings to the root cause.
- `isDirect`: the package is in your package.json.
- `fixAvailable: true`: `npm audit fix` can fix it inside your ranges.
- `fixAvailable: { name, version, isSemVerMajor: true }`: fixing requires upgrading
  `name` to `version`, a breaking change; `npm audit fix --force` would do it blindly.
- `fixAvailable: false`: no published fix reachable.

## Decision guide

1. **Reachability.** A ReDoS in a CLI argument parser used only at build time is not the
   same as one in a request-body parser. Check whether production code calls the
   vulnerable function with attacker-controlled input.
2. **Prod vs dev.** `npm audit --omit=dev` shows what ships. Dev-only issues still matter
   for CI runners that hold deploy keys.
3. **Force a patched transitive version** when the parent has not released yet:
   ```json
   {
     "overrides": { "ip": "^2.0.2" },
     "pnpm": { "overrides": { "ip": "^2.0.2" } },
     "resolutions": { "ip": "^2.0.2" }
   }
   ```
   (`overrides` = npm, `pnpm.overrides` = pnpm, `resolutions` = yarn). Run the tests:
   the parent may not work with the new version.
4. **Accept with a record** when unreachable: add a line to `SECURITY-EXCEPTIONS.md` or the
   PR with package, advisory URL, why it is unreachable, owner and review date.
5. **Never** run `npm audit fix --force` unreviewed: it can downgrade or major-upgrade
   packages.

## CI gate

```yaml
- run: npm ci
- run: npm audit --omit=dev --audit-level=high
- run: npm audit signatures
```

For a softer gate, store the JSON and fail only on new advisories:
`python3 scripts/triage_npm_audit.py audit.json --fail-on critical`.
