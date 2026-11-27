import express from "express";
import { setupLifecycle } from "./lifecycle.mjs";

const app = express();
const server = app.listen(Number(process.env.PORT ?? 3000), process.env.HOST ?? "0.0.0.0", () => process.send?.("ready"));
const lifecycle = setupLifecycle(server, { checks: { db: () => pool.query("select 1") }, onShutdown: [() => pool.end()] });
app.get("/healthz", lifecycle.liveness);
app.get("/readyz", lifecycle.readiness);
