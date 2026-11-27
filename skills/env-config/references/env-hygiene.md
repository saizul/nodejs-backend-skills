# Environment configuration hygiene

## Rules

1. **One reader.** Only `src/config/env.ts` reads `process.env`. Everything else imports
   the typed, frozen `env` object. Tests override by setting `process.env` before import
   or by injecting config.
2. **Validate at startup, fail fast.** Missing or malformed config should crash on boot
   with a list of variable names, not at 3 a.m. on the first request that needs it.
3. **No default secrets.** `process.env.JWT_SECRET || 'dev'` ships a known secret to
   production the day the variable is missing. Required means required.
4. **Types, not strings.** Coerce numbers and booleans in the schema (`"false"` is truthy).
5. **`.env` is for local development.** Production gets variables from the platform:
   Docker/Compose `env_file` or secrets, systemd `EnvironmentFile=` (mode 0600), Kubernetes
   Secrets, a secret manager (AWS Secrets Manager, GCP Secret Manager, Vault, Doppler,
   1Password, Infisical).
6. **Document everything in `.env.example`.** Every variable the code reads, with a
   comment on format and whether it is required. Empty value = required (the checker
   uses this convention for `--env`).
7. **Git.** `.gitignore`: `.env*` then `!.env.example`. If a `.env` was ever committed,
   rotate every secret in it; removing the file does not remove it from history.
8. **Never log config.** Log which variables are set (names) or a hash, never values.
9. **Client bundles.** In full-stack repos, only variables with the framework's public
   prefix (`VITE_`, `NEXT_PUBLIC_`) reach the browser; never put secrets there.

## Loading `.env` locally

| Option | Command |
| --- | --- |
| Node 20.6+ built-in | `node --env-file=.env dist/server.js` (Node 22+: also `--env-file-if-exists=.env`) |
| Node 21.7+ API | `process.loadEnvFile()` |
| dotenv | `import "dotenv/config"` as the very first import |
| npm script | `"dev": "node --env-file=.env --watch src/server.js"` |

Do not load `.env` in production code paths; if you use `dotenv`, it does not override
variables already set by the platform, which is the behaviour you want.

## Alternatives to zod

- `envalid`: `cleanEnv(process.env, { PORT: port({ default: 3000 }), DATABASE_URL: url() })`
- `@t3-oss/env-core`: zod-based, with client/server split for full-stack apps
- NestJS: `ConfigModule.forRoot({ validate: (cfg) => EnvSchema.parse(cfg), isGlobal: true })`
- Fastify: `@fastify/env` with a JSON schema

The checker recognises zod/envalid/env-schema/t3 validation, NestJS `configService.get('X')`
and Prisma `env("X")`.

## Generating secrets

```bash
node -e "console.log(require('crypto').randomBytes(48).toString('base64url'))"
openssl rand -base64 48
```
