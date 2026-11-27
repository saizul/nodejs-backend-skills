---
name: error-handling-patterns
description: Error handling for Node.js backends (Express 4/5, Fastify, NestJS, Hono) - async route errors, a typed error hierarchy, one central error handler returning RFC 9457 problem+json, last-resort process handlers (unhandledRejection, uncaughtException) with graceful exit, and operational vs programmer errors. Includes a checker for empty catch blocks, .catch(() => {}), throw of strings, async Promise executors, Express 4 async handlers without try/catch or a wrapper, missing error middleware, uncaughtException handlers that never exit, and internal error messages sent to clients, plus a drop-in errors.ts. Use when requests hang or crash the process, errors leak to clients, the user asks for consistent API error responses or problem details, or reviews try/catch and async code in a Node.js API.
license: MIT
compatibility: Python 3.8+ standard library only for the checker. The TypeScript asset targets Node 20+.
metadata:
  author: Saizul Amin
  version: "0.1.0"
---

# Error handling patterns

Goal: every error ends up in exactly one place that logs it once, maps it to a status code
and returns a consistent `application/problem+json` body, and the process exits cleanly
when its state is unknown.

Paths below are relative to this skill's folder (in Claude Code: `${CLAUDE_SKILL_DIR}`).

## When to use

- Requests hang on errors, or one bad request crashes the server
- "Make our API errors consistent", "add problem details", "global error handler"
- Reviewing `try/catch`, promises, `async` handlers, `process.on(...)` code
- Migrating Express 4 to 5 (async error behaviour changes)

## When not to use

- What and how to log (fields, redaction, tracing): `logging-and-tracing`
- Retrying failed background jobs: `background-jobs`
- Shutdown on SIGTERM and health checks: `node-deploy` (this skill covers fatal errors only)

## Workflow

1. **Identify the framework and version.** Express major matters most:
   - Express 5: a rejected promise in a handler goes to the error middleware.
   - Express 4: it does not; the request hangs and Node logs an unhandled rejection.
     Fix by upgrading, `require('express-async-errors')` once at startup, or wrapping.
   - Fastify, NestJS, Hono: async errors reach the framework handler.
2. **Run the checker (read-only).**
   ```bash
   python3 scripts/check_error_handling.py src
   python3 scripts/check_error_handling.py src --json --express-major 4
   ```
   Express major is read from the nearest `package.json`. Exit 1 = findings at or
   above `--fail-on` (default `medium`).
3. **Fix in this order:**
   1. `express.async_unhandled` (hanging requests / crashes)
   2. `process.handler_no_exit`, then add the last-resort handlers if missing
   3. `express.no_error_handler` / central handler for the framework
   4. `catch.empty`, `promise.async_executor`, `throw.literal`, `error.raw_to_client`
4. **Introduce the pattern** (show the diff first):
   - Copy [assets/errors.ts](assets/errors.ts): `AppError` subclasses (`NotFoundError`,
     `ValidationError`, `ConflictError`, `UnauthorizedError`, `ForbiddenError`) and
     `toProblem()` which maps any thrown value to RFC 9457 fields.
   - Register one central handler per framework from
     [references/framework-handlers.md](references/framework-handlers.md).
   - Validation errors (zod, class-validator, Fastify schema) become 400/422 with an
     `errors` array; unknown errors become 500 with a generic `detail` and the request id.
5. **Decision rules** (more in [references/principles.md](references/principles.md)):
   - Operational errors (not found, invalid input, timeout, upstream 503): handle, map to 4xx/5xx.
   - Programmer errors (TypeError, undefined is not a function): let them reach the
     handler, return 500, alert; do not try to "recover".
   - `uncaughtException`: log fatal, close servers, `process.exit(1)`. Never continue.
   - Wrap with cause: `throw new AppError('charge failed', { cause: err })`.
   - Do not catch only to log and rethrow at every layer; log once at the edge.
6. **Verify:** re-run the checker; add tests that hit a missing id (404 problem+json),
   invalid body (400/422), and a thrown bug (500 without stack in the body).

## Output

```
Error handling: api (Express 4.21) - 2 high, 3 medium
HIGH  src/routes/users.js:12  async handler without try/catch -> requests hang on DB errors
      fix: npm i express-async-errors and require it first, or upgrade to Express 5
MED   src/server.js:40        uncaughtException handler never exits -> log + exit(1)
MED   src/app.js:3            no error middleware -> add problemHandler (diff below)

Example response after the change:
HTTP/1.1 404  Content-Type: application/problem+json
{"type":"https://example.com/problems/not-found","title":"Not Found","status":404,
 "detail":"User 42 not found","instance":"/users/42","requestId":"9f1c..."}
```
