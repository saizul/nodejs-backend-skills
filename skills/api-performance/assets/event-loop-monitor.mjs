// Event loop delay + heap monitor using only Node core APIs (Node 16+).
// Import once at startup:  import { startEventLoopMonitor } from "./event-loop-monitor.mjs";
//                          const stop = startEventLoopMonitor({ logger, intervalMs: 10_000 });
import { monitorEventLoopDelay, performance } from "node:perf_hooks";

export function startEventLoopMonitor({ logger = console, intervalMs = 10_000, warnP99Ms = 100 } = {}) {
  const h = monitorEventLoopDelay({ resolution: 10 });
  h.enable();
  let lastElu = performance.eventLoopUtilization();

  const timer = setInterval(() => {
    const elu = performance.eventLoopUtilization(lastElu);
    lastElu = performance.eventLoopUtilization();
    const mem = process.memoryUsage();
    const stats = {
      eventLoopDelayP50Ms: +(h.percentile(50) / 1e6).toFixed(1),
      eventLoopDelayP99Ms: +(h.percentile(99) / 1e6).toFixed(1),
      eventLoopDelayMaxMs: +(h.max / 1e6).toFixed(1),
      eventLoopUtilization: +elu.utilization.toFixed(3),
      heapUsedMb: Math.round(mem.heapUsed / 1048576),
      rssMb: Math.round(mem.rss / 1048576),
    };
    const level = stats.eventLoopDelayP99Ms > warnP99Ms ? "warn" : "debug";
    logger[level]?.({ runtime: stats }, "runtime stats");
    h.reset();
  }, intervalMs);
  timer.unref();

  return () => {
    clearInterval(timer);
    h.disable();
  };
}

// Readiness tip: if eventLoopDelayP99Ms stays above ~1s, fail /readyz so the load
// balancer sends traffic elsewhere while the instance recovers.
