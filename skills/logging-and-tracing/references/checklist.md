# Logging and tracing checklist

## Logs
- [ ] One logger (pino) for the whole app; no `console.*` in server code
- [ ] JSON to stdout in production; the platform (Docker, systemd/journald, k8s) ships it.
      No log files written by the app unless there is no collector.
- [ ] `level` from `LOG_LEVEL`, default `info`; `debug` only while investigating
- [ ] Every line has: `time`, `level`, `msg`, `service`, `env`, `reqId` (HTTP) or `jobId` (workers)
- [ ] Errors logged as objects: `logger.error({ err }, 'msg')` so `type`, `message`, `stack`
      and `cause` are serialized (`pino.stdSerializers.errWithCause`)
- [ ] Message is a constant string; variables go in fields (`{ orderId }`), so you can search
- [ ] Redaction for `authorization`, `cookie`, `set-cookie`, `password`, `token`, `apiKey`;
      never log full request bodies on auth/payment routes
- [ ] PII policy: email/phone/IP only where needed, hashed or truncated otherwise; retention set
- [ ] Access logs skip health checks; slow requests (>1s) logged at `warn`
- [ ] Log volume budget: no logging inside tight loops; sample high-volume debug logs

## Request ids and correlation
- [ ] Accept a valid incoming `x-request-id` (or `traceparent`), else generate a UUID
- [ ] Return it in the response header and in problem+json bodies
- [ ] Pass it to downstream HTTP calls and job payloads (`jobId`, `requestId` fields)
- [ ] With OpenTelemetry, include `trace_id`/`span_id` in log lines (the pino
      instrumentation injects them) so logs link to traces

## Tracing (OpenTelemetry)
- [ ] SDK starts before anything else: `node --import ./instrumentation.mjs dist/server.js`
- [ ] `OTEL_SERVICE_NAME`, `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_RESOURCE_ATTRIBUTES=deployment.environment=prod`
- [ ] Noisy instrumentations disabled (fs, dns) or filtered
- [ ] Sampling: `OTEL_TRACES_SAMPLER=parentbased_traceidratio`, `OTEL_TRACES_SAMPLER_ARG=0.1` for busy services
- [ ] `sdk.shutdown()` on SIGTERM so the last spans are flushed
- [ ] Custom spans around business steps that matter (charge, sync, export), with attributes, not PII

## Metrics (minimum)
- [ ] Request rate, error rate, latency p50/p95/p99 per route (RED)
- [ ] Event loop delay, heap used, GC pauses (`api-performance`)
- [ ] Queue depth, job failures, job duration (`background-jobs`)
