// Typed application errors + RFC 9457 problem details mapping.
// Framework-neutral: use toProblem() in Express, Fastify, NestJS or Hono error handlers.

export interface Problem {
  type: string;
  title: string;
  status: number;
  detail?: string;
  instance?: string;
  requestId?: string;
  errors?: Array<{ path: string; message: string }>;
  [extension: string]: unknown;
}

const PROBLEM_BASE = process.env.PROBLEM_TYPE_BASE ?? "about:blank";

export class AppError extends Error {
  readonly status: number;
  readonly code: string;
  readonly expose: boolean;
  readonly details?: Problem["errors"];

  constructor(
    message: string,
    opts: { status?: number; code?: string; expose?: boolean; cause?: unknown; details?: Problem["errors"] } = {},
  ) {
    super(message, { cause: opts.cause });
    this.name = new.target.name;
    this.status = opts.status ?? 500;
    this.code = opts.code ?? "internal";
    this.expose = opts.expose ?? this.status < 500;
    this.details = opts.details;
  }
}

export class ValidationError extends AppError {
  constructor(message = "Request validation failed", details: Problem["errors"] = [], cause?: unknown) {
    super(message, { status: 422, code: "validation", details, cause });
  }
}
export class UnauthorizedError extends AppError {
  constructor(message = "Authentication required") {
    super(message, { status: 401, code: "unauthorized" });
  }
}
export class ForbiddenError extends AppError {
  constructor(message = "Not allowed") {
    super(message, { status: 403, code: "forbidden" });
  }
}
export class NotFoundError extends AppError {
  constructor(message = "Not found") {
    super(message, { status: 404, code: "not-found" });
  }
}
export class ConflictError extends AppError {
  constructor(message = "Conflict") {
    super(message, { status: 409, code: "conflict" });
  }
}
export class UpstreamError extends AppError {
  constructor(message = "Upstream service unavailable", cause?: unknown) {
    super(message, { status: 503, code: "upstream", expose: false, cause });
  }
}

const TITLES: Record<number, string> = {
  400: "Bad Request", 401: "Unauthorized", 403: "Forbidden", 404: "Not Found", 409: "Conflict",
  413: "Content Too Large", 415: "Unsupported Media Type", 422: "Unprocessable Content",
  429: "Too Many Requests", 500: "Internal Server Error", 502: "Bad Gateway",
  503: "Service Unavailable", 504: "Gateway Timeout",
};

/** zod-like errors (anything with an `issues` array) become 422 with field paths. */
function isZodLike(err: unknown): err is { issues: Array<{ path: Array<string | number>; message: string }> } {
  return typeof err === "object" && err !== null && Array.isArray((err as { issues?: unknown }).issues);
}

/** Map any thrown value to a problem object. Never exposes 5xx messages or stacks. */
export function toProblem(err: unknown, ctx: { url?: string; requestId?: string } = {}): Problem {
  let status = 500;
  let code = "internal";
  let detail: string | undefined;
  let errors: Problem["errors"];

  if (err instanceof AppError) {
    status = err.status;
    code = err.code;
    detail = err.expose ? err.message : undefined;
    errors = err.details;
  } else if (isZodLike(err)) {
    status = 422;
    code = "validation";
    detail = "Request validation failed";
    errors = err.issues.map((i) => ({ path: i.path.join("."), message: i.message }));
  } else if (typeof err === "object" && err !== null) {
    // Errors from frameworks/body parsers carry status/statusCode (e.g. 400 invalid JSON, 413 too large)
    const s = Number((err as { status?: number; statusCode?: number }).status ?? (err as { statusCode?: number }).statusCode);
    if (s >= 400 && s < 500) {
      status = s;
      code = "client";
      detail = (err as Error).message;
    }
  }
  return {
    type: PROBLEM_BASE === "about:blank" ? "about:blank" : `${PROBLEM_BASE}/${code}`,
    title: TITLES[status] ?? (status >= 500 ? "Server Error" : "Client Error"),
    status,
    ...(detail ? { detail } : {}),
    ...(ctx.url ? { instance: ctx.url } : {}),
    ...(ctx.requestId ? { requestId: ctx.requestId } : {}),
    ...(errors?.length ? { errors } : {}),
  };
}
