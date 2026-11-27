# Graceful shutdown and health checks

## The sequence

1. Receive SIGTERM (Docker stop, Kubernetes, systemd stop, PM2 reload).
2. Mark not ready: `/readyz` returns 503 so the load balancer stops routing new requests.
3. Wait a few seconds (`drainMs`): load balancers poll readiness; Kubernetes endpoints
   take time to update. Skip on platforms without a load balancer.
4. `server.close()`: stop accepting new connections; in-flight requests finish.
   Node 19+ closes idle keep-alive sockets on `close()`; `server.closeIdleConnections()` and
   `server.closeAllConnections()` exist for older/edge cases.
5. Close resources in reverse order of creation: queue workers (`await worker.close()`),
   DB pools (`pool.end()`, `prisma.$disconnect()`), Redis (`quit()`), OpenTelemetry (`sdk.shutdown()`), logger flush.
6. `process.exit(0)`. A hard timeout (`setTimeout(..., n).unref()`) exits 1 if anything hangs.

Total time must stay below the platform's kill timeout: Docker 10 s default
(`--stop-timeout`, `stop_grace_period`), Kubernetes `terminationGracePeriodSeconds` 30 s,
systemd `TimeoutStopSec` 90 s default, PM2 `kill_timeout` 1.6 s default (raise it).

## Framework hooks

| Framework | Hook |
| --- | --- |
| Express / node:http | `assets/lifecycle.mjs` around `app.listen()`'s server |
| Fastify | `close-with-grace` + `app.close()` (runs `onClose` hooks; `@fastify/under-pressure` for load shedding) |
| NestJS | `app.enableShutdownHooks()`; implement `OnApplicationShutdown`; `@nestjs/terminus` for health |
| Hono (Node) | `serve()` returns a server: pass it to `setupLifecycle` |

## Health endpoints

| Endpoint | Answers | Checks | Failure means |
| --- | --- | --- | --- |
| `/healthz` (liveness) | Is the process alive and not stuck? | Nothing external; responds from the event loop | Restart the process |
| `/readyz` (readiness) | Should it get traffic now? | DB/Redis ping with short timeouts, not shutting down, optionally event loop delay | Take out of rotation, do not restart |

Rules: keep them unauthenticated but cheap, exclude them from access logs and rate limits,
never return secrets or versions of internal dependencies to the public internet (bind
them to an internal port or restrict at the proxy if needed).

## Test it

```bash
node dist/server.js & PID=$!
npx autocannon -c 20 -d 15 http://localhost:3000/products &
sleep 5 && kill -TERM $PID
wait            # autocannon should report 0 errors and 0 non-2xx
```
