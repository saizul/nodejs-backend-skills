// Health endpoints + graceful shutdown for any Node HTTP server (Express, Fastify's
// app.server, NestJS app.getHttpServer(), Hono's @hono/node-server).
//
//   const server = app.listen(port, host);
//   const lifecycle = setupLifecycle(server, {
//     checks: { db: () => pool.query("select 1"), redis: () => redis.ping() },
//     onShutdown: [() => worker?.close(), () => pool.end(), () => redis.quit()],
//     logger,
//   });
//   app.get("/healthz", lifecycle.liveness);
//   app.get("/readyz", lifecycle.readiness);

export function setupLifecycle(server, { checks = {}, onShutdown = [], logger = console, timeoutMs = 10_000, drainMs = 5_000 } = {}) {
  let shuttingDown = false;

  // Keep-alive sockets must not hold the server open forever after close().
  server.keepAliveTimeout = 65_000; // > load balancer idle timeout (AWS ALB default 60 s)
  server.headersTimeout = 66_000;

  const liveness = (_req, res) => {
    res.statusCode = 200;
    res.setHeader("content-type", "application/json");
    res.end(JSON.stringify({ status: "ok" }));
  };

  const readiness = async (_req, res) => {
    const results = {};
    let ok = !shuttingDown;
    for (const [name, fn] of Object.entries(checks)) {
      try {
        await Promise.race([fn(), new Promise((_, rej) => setTimeout(() => rej(new Error("timeout")), 2_000))]);
        results[name] = "ok";
      } catch {
        results[name] = "fail";
        ok = false;
      }
    }
    res.statusCode = ok ? 200 : 503;
    res.setHeader("content-type", "application/json");
    res.end(JSON.stringify({ status: ok ? "ok" : shuttingDown ? "shutting_down" : "degraded", checks: results }));
  };

  async function shutdown(signal, code = 0) {
    if (shuttingDown) return;
    shuttingDown = true;
    logger.info?.({ signal }, "shutdown started");
    const force = setTimeout(() => {
      logger.error?.("shutdown timed out, forcing exit");
      process.exit(1);
    }, timeoutMs + drainMs);
    force.unref();

    // 1. Readiness now fails; give the load balancer time to stop sending traffic.
    await new Promise((r) => setTimeout(r, drainMs).unref());
    // 2. Stop accepting connections and wait for in-flight requests.
    await new Promise((resolve) => server.close(() => resolve()));
    server.closeIdleConnections?.();
    // 3. Close resources (DB pools, Redis, queue workers, OpenTelemetry SDK).
    for (const fn of onShutdown) {
      try {
        await fn();
      } catch (err) {
        logger.error?.({ err }, "error during shutdown");
      }
    }
    logger.info?.("shutdown complete");
    process.exit(code);
  }

  process.once("SIGTERM", () => void shutdown("SIGTERM"));
  process.once("SIGINT", () => void shutdown("SIGINT"));
  return { liveness, readiness, shutdown, isShuttingDown: () => shuttingDown };
}
