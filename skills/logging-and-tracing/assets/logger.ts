// Structured logging with pino: JSON in production, redaction, request ids, child loggers.
// npm i pino pino-http   (dev: npm i -D pino-pretty)
import { AsyncLocalStorage } from "node:async_hooks";
import { randomUUID } from "node:crypto";
import type { IncomingMessage, ServerResponse } from "node:http";
import pino from "pino";
import { pinoHttp } from "pino-http";

const isDev = process.env.NODE_ENV === "development";

export const logger = pino({
  level: process.env.LOG_LEVEL ?? "info",
  base: { service: process.env.OTEL_SERVICE_NAME ?? "api", env: process.env.NODE_ENV },
  timestamp: pino.stdTimeFunctions.isoTime,
  redact: {
    paths: [
      "req.headers.authorization",
      "req.headers.cookie",
      'res.headers["set-cookie"]',
      "*.password",
      "*.token",
      "*.accessToken",
      "*.refreshToken",
      "*.apiKey",
      "*.secret",
    ],
    censor: "[redacted]",
  },
  serializers: { err: pino.stdSerializers.errWithCause },
  ...(isDev ? { transport: { target: "pino-pretty", options: { singleLine: true } } } : {}),
});

/** Per-request context, readable anywhere in the call chain (services, repositories). */
const als = new AsyncLocalStorage<{ requestId: string; log: pino.Logger }>();
export const requestContext = () => als.getStore();
export const log = () => als.getStore()?.log ?? logger;

const REQUEST_ID_RE = /^[\w.:-]{1,128}$/;

export const httpLogger = pinoHttp({
  logger,
  genReqId(req: IncomingMessage, res: ServerResponse) {
    const incoming = req.headers["x-request-id"];
    const id = typeof incoming === "string" && REQUEST_ID_RE.test(incoming) ? incoming : randomUUID();
    res.setHeader("x-request-id", id);
    return id;
  },
  customLogLevel(_req, res, err) {
    if (err || res.statusCode >= 500) return "error";
    if (res.statusCode >= 400) return "warn";
    return "info";
  },
  autoLogging: { ignore: (req) => req.url === "/healthz" || req.url === "/readyz" },
});

/** Express/Connect middleware: run the rest of the request inside the ALS context. */
export function withRequestContext(req: IncomingMessage & { id?: unknown; log?: pino.Logger }, _res: unknown, next: () => void) {
  als.run({ requestId: String(req.id), log: req.log ?? logger }, next);
}

// Usage (Express):
//   app.use(httpLogger); app.use(withRequestContext);
//   log().info({ orderId }, "order created");
//   logger.error({ err }, "charge failed");   // error object first, message second
