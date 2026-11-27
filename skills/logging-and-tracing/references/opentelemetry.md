# OpenTelemetry for Node.js: the basics

## Install

```bash
npm i @opentelemetry/sdk-node @opentelemetry/auto-instrumentations-node \
      @opentelemetry/exporter-trace-otlp-http @opentelemetry/exporter-metrics-otlp-http
```

## Start it first

Auto-instrumentation works by patching modules (`http`, `express`, `pg`, `ioredis`,
`undici`, ...) when they are loaded, so the SDK must start before your app imports them.

- ESM / TypeScript output as ESM: `node --import ./instrumentation.mjs dist/server.js`
- CommonJS: `node --require ./instrumentation.js dist/server.js`
- Zero-code option: `node --require @opentelemetry/auto-instrumentations-node/register app.js`
  configured only with `OTEL_*` environment variables
- Docker: `CMD ["node", "--import", "./instrumentation.mjs", "dist/server.js"]`
- PM2: `node_args: "--import ./instrumentation.mjs"`

`assets/instrumentation.mjs` in this skill is a minimal SDK setup.

## Environment

| Variable | Example |
| --- | --- |
| `OTEL_SERVICE_NAME` | `orders-api` |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `http://otel-collector:4318` |
| `OTEL_EXPORTER_OTLP_HEADERS` | `authorization=Bearer ...` (secret; keep out of logs) |
| `OTEL_RESOURCE_ATTRIBUTES` | `deployment.environment=production,service.version=1.4.2` |
| `OTEL_TRACES_SAMPLER` / `_ARG` | `parentbased_traceidratio` / `0.1` |
| `OTEL_NODE_DISABLED_INSTRUMENTATIONS` | `fs,dns,net` |

Send to an OpenTelemetry Collector rather than straight to a vendor; it batches,
retries and lets you switch backends (Jaeger, Tempo, Honeycomb, Datadog, Grafana Cloud).

## Custom spans

```ts
import { trace, SpanStatusCode } from "@opentelemetry/api";
const tracer = trace.getTracer("orders");

export async function chargeOrder(order) {
  return tracer.startActiveSpan("charge order", async (span) => {
    span.setAttributes({ "order.id": order.id, "order.amount_cents": order.amountCents });
    try {
      return await provider.charge(order);
    } catch (err) {
      span.recordException(err);
      span.setStatus({ code: SpanStatusCode.ERROR });
      throw err;
    } finally {
      span.end();
    }
  });
}
```

## Logs linked to traces

`@opentelemetry/instrumentation-pino` (part of auto-instrumentations) adds `trace_id`,
`span_id` and `trace_flags` to every pino line written inside a span. In the log backend,
link `trace_id` to the trace view.

## Propagation to jobs

HTTP propagation (`traceparent` header) is automatic. For queues, inject the context into
the job data and extract it in the worker:

```ts
import { context, propagation } from "@opentelemetry/api";
const carrier = {}; propagation.inject(context.active(), carrier);
await queue.add("send-email", { ...data, otel: carrier });
// worker
const ctx = propagation.extract(context.active(), job.data.otel ?? {});
await context.with(ctx, () => tracer.startActiveSpan("send-email", async (span) => { ...; span.end(); }));
```
