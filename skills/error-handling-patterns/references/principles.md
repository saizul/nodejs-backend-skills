# Error handling principles

## Operational vs programmer errors

| Kind | Examples | Handle by |
| --- | --- | --- |
| Operational | invalid input, not found, auth failure, timeout, upstream 5xx, unique violation | Map to a 4xx/5xx problem; retry upstream calls with backoff where safe |
| Programmer | TypeError, wrong argument, undefined property, failed assertion | Let it propagate; 500 + alert; fix the code. Never swallow |
| Fatal | uncaughtException, out of memory, corrupted state | Log, stop accepting traffic, exit(1); the supervisor restarts |

## Rules

1. Throw `Error` instances (or subclasses), never strings or plain objects.
2. Add context with `cause`: `throw new UpstreamError("payment provider failed", err)`;
   pino serializes `err.cause` chains.
3. Catch only where you can do something: translate, retry, add context, or clean up
   (`finally`). Otherwise let it bubble to the central handler.
4. Log once, at the edge (central handler or job runner), with the request/job id.
5. Never put stack traces, SQL, file paths or upstream responses in the HTTP body for 5xx.
6. Map database errors deliberately: Postgres `23505` (unique) -> 409, `23503` (FK) ->
   409/422, `57014` (statement timeout) -> 503; Prisma `P2002` -> 409, `P2025` -> 404.
7. Timeouts everywhere: `AbortSignal.timeout(5000)` on `fetch`, statement timeouts on the DB.
   A request without a timeout is an error that never fires.
8. `Promise.all` rejects on the first error and leaves the others running; use
   `Promise.allSettled` when you need every result.
9. Event emitters and streams: attach `'error'` listeners (or use `stream.pipeline`),
   otherwise the error is thrown as uncaught.
10. Do not `return res.status(500)` from deep layers; throw and let the handler respond.

## Problem details (RFC 9457) quick reference

- Media type: `application/problem+json`
- Members: `type` (URI, `about:blank` default), `title` (short, same for every occurrence
  of the type), `status`, `detail` (this occurrence), `instance` (URI of this occurrence).
- Extensions are allowed: `requestId`, `errors` (field list), `retryAfter`.
- Clients switch on `type` (or a stable `code`), never on `detail` text.
