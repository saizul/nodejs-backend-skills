# Central error handlers

All examples use `toProblem()` and `AppError` from `assets/errors.ts` and a pino logger
(see `logging-and-tracing`). Log 5xx at `error` with the error object; 4xx at `info`/`warn` or not at all.

## Express 5

```ts
import type { ErrorRequestHandler } from "express";
export const problemHandler: ErrorRequestHandler = (err, req, res, next) => {
  if (res.headersSent) return next(err);            // let Express close the connection
  const problem = toProblem(err, { url: req.originalUrl, requestId: String(req.id ?? "") });
  if (problem.status >= 500) req.log?.error({ err }, "request failed");
  res.status(problem.status).type("application/problem+json").json(problem);
};
app.use((req, res, next) => next(new NotFoundError(`No route ${req.method} ${req.path}`)));
app.use(problemHandler);                            // last
```

## Express 4

Same handler, plus one of:

```js
require("express-async-errors");                    // first line of the app, patches the router
// or
const asyncHandler = (fn) => (req, res, next) => Promise.resolve(fn(req, res, next)).catch(next);
router.get("/users/:id", asyncHandler(async (req, res) => { ... }));
```

## Fastify 5

```ts
app.setErrorHandler((err, request, reply) => {
  // Fastify validation errors: err.validation is an array; map to 422/400
  const problem = err.validation
    ? toProblem(new ValidationError("Request validation failed",
        err.validation.map((v) => ({ path: v.instancePath || String(v.params?.missingProperty ?? ""), message: v.message ?? "" }))))
    : toProblem(err, { url: request.url, requestId: request.id });
  if (problem.status >= 500) request.log.error({ err }, "request failed");
  reply.status(problem.status).type("application/problem+json").send(problem);
});
app.setNotFoundHandler((request, reply) => {
  reply.status(404).type("application/problem+json").send(toProblem(new NotFoundError(), { url: request.url, requestId: request.id }));
});
```

## NestJS 11

```ts
@Catch()
export class ProblemFilter implements ExceptionFilter {
  constructor(private readonly logger: Logger) {}
  catch(exception: unknown, host: ArgumentsHost) {
    const ctx = host.switchToHttp();
    const req = ctx.getRequest(); const res = ctx.getResponse();
    const err = exception instanceof HttpException
      ? new AppError(exception.message, { status: exception.getStatus(), code: "http" })
      : exception;
    const problem = toProblem(err, { url: req.url, requestId: req.id });
    if (problem.status >= 500) this.logger.error(exception);
    res.status(problem.status).type("application/problem+json").send(problem);   // Express adapter
  }
}
app.useGlobalFilters(new ProblemFilter(new Logger("http")));
```

## Hono 4

```ts
app.onError((err, c) => {
  const problem = toProblem(err, { url: c.req.path, requestId: c.get("requestId") });
  if (problem.status >= 500) console.error(err);
  return c.json(problem, problem.status as 500, { "Content-Type": "application/problem+json" });
});
app.notFound((c) => c.json(toProblem(new NotFoundError(), { url: c.req.path }), 404));
```

## Process-level last resort (all frameworks)

```ts
process.on("unhandledRejection", (reason) => {
  logger.fatal({ err: reason }, "unhandled rejection");
  shutdown(1);                                      // close server, drain, then process.exit(1)
});
process.on("uncaughtException", (err, origin) => {
  logger.fatal({ err, origin }, "uncaught exception");
  shutdown(1);
});
```

Keep `shutdown()` idempotent and give it a hard timeout (`setTimeout(() => process.exit(1), 10_000).unref()`).
`node-deploy` has the full graceful shutdown module.
