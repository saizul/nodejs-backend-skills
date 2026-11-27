# Manual review checklist

Use after the scanner. Mark each item ok / issue / n/a in the report.

## Authentication
- [ ] Passwords hashed with argon2id (or bcrypt cost >= 12); never reversible
- [ ] Login, password reset and OTP endpoints are rate limited per IP and per account
- [ ] Reset tokens: random 32 bytes, stored hashed, single use, expire in <= 1 hour
- [ ] JWT: algorithm pinned, `iss`/`aud` checked, access token lifetime <= 15 min,
      refresh tokens rotated and revocable; tokens not stored in `localStorage` for
      high-value apps (prefer httpOnly cookies + CSRF protection)
- [ ] Sessions regenerated on login (`req.session.regenerate`) and destroyed on logout

## Authorization
- [ ] Every route has an explicit auth decision (deny by default; list public routes)
- [ ] Object-level checks: queries filter by owner/tenant (`WHERE id = $1 AND org_id = $2`)
- [ ] Admin routes check roles server-side, not just hidden in the UI
- [ ] Multi-tenant: tenant id comes from the token, never from the body

## Input and output
- [ ] Schema validation on body, query and params (zod/valibot/TypeBox/class-validator with
      `whitelist: true, forbidNonWhitelisted: true`)
- [ ] Body size limits (`express.json({ limit: '100kb' })`, Fastify `bodyLimit`)
- [ ] No user-controlled URLs fetched without an allow-list (SSRF; block 169.254.169.254,
      10/8, 172.16/12, 192.168/16, ::1, and re-check after DNS resolution)
- [ ] File uploads: size limit, content sniffing, random file names, stored outside static dirs
- [ ] Responses never include password hashes, tokens or internal ids that should be hidden
      (serialize with an explicit DTO / Fastify response schema)

## Transport and browser
- [ ] HTTPS only; HSTS via helmet or the proxy
- [ ] CORS allow-list; no `*` with credentials
- [ ] CSRF protection for cookie-authenticated state-changing routes (SameSite=Lax plus
      a token or `Origin` header check)
- [ ] `trust proxy` configured exactly (number of hops), not `true` on a directly exposed server

## Operations
- [ ] Secrets from env/secret manager; `.env` not committed (`env-config`)
- [ ] Dependencies audited (`package-json-audit`)
- [ ] Errors do not leak stack traces; logs do not contain tokens (`logging-and-tracing`)
- [ ] Runs as non-root, read-only filesystem where possible (`node-deploy`)
