# package.json rules

| Rule | Sev | Why it matters | Fix |
| --- | --- | --- | --- |
| `engines.missing` | medium | CI, Docker and teammates silently use different Node majors | `"engines": { "node": ">=22" }`; `.npmrc`: `engine-strict=true`; match `.nvmrc`/Dockerfile |
| `engines.loose` | low | `*` documents nothing | Lowest LTS you test |
| `lockfile.missing` | high | Every install resolves new transitive versions, including a hijacked one | Commit the lockfile; `npm ci` (fails if lock and package.json disagree) |
| `lockfile.out_of_sync` | medium | `package-lock.json` (v2/v3) records different ranges than `package.json`, so `npm ci` exits with an error in CI and Docker | `npm install`, then commit both files in the same change |
| `lockfile.multiple` | medium | Two managers drift apart | Delete extra lockfiles; `"packageManager": "npm@10.9.2"`; `corepack enable` |
| `version.unbounded` | high (deps) | `*`, `latest`, `>=x` pull future majors on fresh installs/`npm update` | `^x.y.z` and the lockfile |
| `version.url` | medium | `github:org/repo#main` changes without a version bump; no integrity in some managers | Pin a commit SHA or publish to a registry |
| `scripts.pipe_to_shell` | high | Remote code runs on dev machines and CI | Vendor or verify by checksum |
| `scripts.sudo`, `scripts.rm_root` | medium/high | Root or destructive commands in scripts | Remove |
| `scripts.install_hook` | low/medium | Install hooks are the main npm malware vector; many teams install with `--ignore-scripts` | Use `prepare` (runs for local installs and git deps) or an explicit `setup` script |
| `scripts.dev_runtime` | medium | nodemon/ts-node in prod: slower start, more memory, dev deps required | Build with `tsc`/`tsup`, run `node dist/server.js` (or Node 22.18+/23.6+ type stripping for simple TS) |
| `deps.dev_in_prod` | low | Bigger images, bigger attack surface | `npm i -D <pkg>`; production install with `npm ci --omit=dev` |
| `deps.duplicate` | low | Confusing, version drift | Keep one |
| `deps.deprecated` | low | No security fixes | Replacement in the message |
| `publish.not_private` | low | `npm publish` by accident publishes source, `.env` | Apps: `"private": true`; libraries: `"files"` allow-list, check `npm pack --dry-run` |
| `meta.package_manager` | info | Corepack pins the manager version | Add `packageManager` |
| `node_modules.install_scripts` | info | Lists what runs on install | Expected for esbuild, sharp, bcrypt, @swc; investigate anything unknown |

## Install hardening checklist

- [ ] CI and Docker use `npm ci` (or `pnpm install --frozen-lockfile`, `yarn install --immutable`)
- [ ] Production install omits dev deps: `npm ci --omit=dev`
- [ ] Consider `npm ci --ignore-scripts` then `npm rebuild <native-pkg>` for the few that need it
      (pnpm 10 blocks dependency install scripts by default; allow with `onlyBuiltDependencies`)
- [ ] `npm audit signatures` in CI verifies registry signatures and provenance
- [ ] Dependabot or Renovate opens grouped update PRs weekly
- [ ] New dependencies reviewed: maintainers, weekly downloads, last release, install scripts
