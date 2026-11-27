# Framework hardening snippets

## Express 5

```js
import express from "express";
import helmet from "helmet";
import cors from "cors";
import { rateLimit } from "express-rate-limit";

const app = express();
app.disable("x-powered-by");
app.set("trust proxy", 1);                         // exactly one proxy (nginx / load balancer)
app.use(helmet());
app.use(cors({ origin: ["https://app.example.com"], credentials: true }));
app.use(express.json({ limit: "100kb" }));
app.use("/auth", rateLimit({ windowMs: 15 * 60_000, limit: 20, standardHeaders: "draft-8", legacyHeaders: false }));

res.cookie("sid", value, { httpOnly: true, secure: true, sameSite: "lax", maxAge: 7 * 864e5 });
```

Express 5 forwards rejected promises from async handlers to the error handler; Express 4
does not (see `error-handling-patterns`).

## Fastify 5

```js
import Fastify from "fastify";
const app = Fastify({ logger: true, bodyLimit: 1_048_576, trustProxy: 1 });
await app.register(import("@fastify/helmet"));
await app.register(import("@fastify/cors"), { origin: ["https://app.example.com"], credentials: true });
await app.register(import("@fastify/rate-limit"), { max: 100, timeWindow: "1 minute" });
// Response schemas strip unknown fields: never leaks passwordHash by accident
app.get("/me", { schema: { response: { 200: UserPublic } } }, handler);
```

## NestJS 11

```ts
const app = await NestFactory.create(AppModule);
app.use(helmet());
app.enableCors({ origin: ["https://app.example.com"], credentials: true });
app.useGlobalPipes(new ValidationPipe({ whitelist: true, forbidNonWhitelisted: true, transform: true }));
// app.module.ts
ThrottlerModule.forRoot([{ ttl: 60_000, limit: 100 }]) // + APP_GUARD ThrottlerGuard
// JWT
JwtModule.register({ secret: process.env.JWT_SECRET, signOptions: { expiresIn: "15m", algorithm: "HS256" },
  verifyOptions: { algorithms: ["HS256"] } })
```

## Hono 4

```ts
import { Hono } from "hono";
import { secureHeaders } from "hono/secure-headers";
import { cors } from "hono/cors";
import { bodyLimit } from "hono/body-limit";
import { setCookie } from "hono/cookie";

const app = new Hono();
app.use(secureHeaders());
app.use("/api/*", cors({ origin: ["https://app.example.com"], credentials: true }));
app.use(bodyLimit({ maxSize: 100 * 1024 }));
setCookie(c, "sid", value, { httpOnly: true, secure: true, sameSite: "Lax", path: "/" });
// hono/jwt: jwt({ secret, alg: "HS256" }) - pin the algorithm
```

## JWT verification (jsonwebtoken / jose)

```js
jwt.verify(token, process.env.JWT_SECRET, { algorithms: ["HS256"], issuer: "https://api.example.com", audience: "web" });

import { jwtVerify, createRemoteJWKSet } from "jose";
const JWKS = createRemoteJWKSet(new URL("https://issuer.example.com/.well-known/jwks.json"));
await jwtVerify(token, JWKS, { algorithms: ["RS256"], issuer: "https://issuer.example.com", audience: "api" });
```

## Safe file download

```js
const base = path.resolve("uploads");
const target = path.resolve(base, req.params.name);
if (!target.startsWith(base + path.sep)) return res.status(404).end();
res.sendFile(target);
```
