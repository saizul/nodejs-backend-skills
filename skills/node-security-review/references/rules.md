# Scanner rules

Every rule: what it means, typical false positives, the fix. Severity is the default.

| Rule | Sev | Meaning | False positives | Fix |
| --- | --- | --- | --- | --- |
| `code.eval` | high | `eval()` runs a string as code | Build scripts on trusted input | `JSON.parse`, lookup tables, a real parser (e.g. `expr-eval` with a whitelist) |
| `code.new_function` | high | `new Function(str)` is eval | Template engines compiling trusted templates | Write the function; precompile templates at build time |
| `code.string_timer` | medium | `setTimeout("code")` evals | - | Pass a function |
| `code.vm` | medium | `node:vm` is documented as *not* a security mechanism | Trusted plugin code | Separate process/container with no secrets; `isolated-vm` if you must |
| `exec.shell_injection` | high | `exec`/`execSync` with `${}` or `+` runs through `/bin/sh` | Constant inputs only | `execFile('git', ['log', ref])`, validate against a regex/allow-list, `--` before user args |
| `exec.shell_true` | medium | `spawn(..., { shell: true })` | Fixed command strings | Drop `shell`, pass an array |
| `path.traversal` | high | `req.params/query/body` reaches `path.join`, `fs.*`, `sendFile` | Input already validated as an id | `path.basename`, `{ root }`, or `const p = path.resolve(base, x); if (!p.startsWith(base + path.sep)) 403` |
| `sql.injection` | high | SQL template/concatenation with variables | Identifiers from a fixed allow-list | Placeholders: pg `$1`, mysql2 `?`, knex bindings, Prisma `$queryRaw\`...\`` (tagged), `sql\`\`` tags |
| `jwt.no_algorithms` | medium | `jwt.verify` trusts the token header's `alg` | Library wrappers that set it elsewhere | `{ algorithms: ['HS256'], issuer, audience, maxAge }` |
| `jwt.none_alg` | high | `none` accepts unsigned tokens | - | Remove |
| `jwt.ignore_expiration` | medium | Expired tokens accepted | Tooling that inspects old tokens | Remove; short access tokens + refresh rotation |
| `jwt.decode` | info | Decoding is not verifying | Reading `kid` before verify | Verify first |
| `cookie.flags` | medium | Cookie without `httpOnly` and/or `secure` | Non-sensitive UI preference cookies | `{ httpOnly: true, secure: true, sameSite: 'lax', path: '/', maxAge }` |
| `session.cookie_flags` | medium | `express-session`/`cookie-session` without `secure` | Local dev only (gate on `NODE_ENV`) | `cookie: { secure: true, httpOnly: true, sameSite: 'lax' }`, `trust proxy`, a real store (Redis), not MemoryStore |
| `secret.hardcoded` | high | Literal password/secret/key/token (value hidden in output) | Test fixtures, public keys | Env var or secret manager; **rotate** the value; scan git history (`gitleaks git`) |
| `tls.disabled` | high | `rejectUnauthorized: false` / `NODE_TLS_REJECT_UNAUTHORIZED=0` | - | `ca:` option or `NODE_EXTRA_CA_CERTS` |
| `cors.credentials_any_origin` | high | Any site can make credentialed requests | - | `origin: ['https://app.example.com']` or a function checking an allow-list |
| `crypto.weak_hash` | low | MD5/SHA-1 | ETags, cache keys | sha256 (for password hashing use argon2id or bcrypt) |
| `crypto.insecure_random` | medium | `Math.random()` for tokens, OTPs, ids | Jitter, sampling (rename the variable or ignore) | `crypto.randomBytes(32).toString('base64url')`, `crypto.randomInt`, `randomUUID` |
| `redirect.open` | medium | `res.redirect(req.query.next)` | Value validated just above | Only relative paths (`/^\/(?!\/)/`) or an allow-list |
| `regex.user_input` | medium | `new RegExp(req.query.x)` (ReDoS) | - | Escape input, cap length, or use `includes` |
| `require.user_input` | high | Module path from request | - | Map names to modules |
| `mass_assignment` | medium | `Model.create(req.body)` lets clients set `role`, `isAdmin` | Body validated and stripped by a schema first | `const data = Schema.parse(req.body)` with explicit fields |
| `proto.merge` | medium | Deep merge of request input (`__proto__`) | - | Validate first; `Object.create(null)`; modern lodash still needs care with `set` |
| `error.stack_leak` | medium | Stack traces sent to clients | Dev-only error page | Log it; return problem+json with a request id (`error-handling-patterns`) |
| `app.no_security_headers` | medium | No helmet / `@fastify/helmet` / `secureHeaders` | Headers set by the proxy/CDN (verify with `curl -I`) | Add the middleware |
| `app.no_rate_limit` | low | No rate limiter package found | Gateway, Cloudflare or nginx limits | `express-rate-limit`, `@fastify/rate-limit`, `@nestjs/throttler`, `hono-rate-limiter` with a Redis store for >1 instance |

## Limits

The scanner reads text, not an AST. It follows one call's arguments, not data flow across
functions, so `const p = req.query.x; exec(\`ls ${p}\`)` is still caught (template with
`${}`), but `fs.readFile(p)` with `p` from another function is not. Treat a clean run as
"no obvious mistakes", never as "secure".
