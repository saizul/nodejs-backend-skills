import express from "express";
import helmet from "helmet";
import rateLimit from "express-rate-limit";
import jwt from "jsonwebtoken";
import path from "node:path";
import { execFile } from "node:child_process";
import crypto from "node:crypto";

const app = express();
app.use(helmet());
app.use("/auth", rateLimit({ windowMs: 15 * 60 * 1000, limit: 20 }));

const UPLOADS = path.resolve("uploads");

app.get("/files/:name", (req, res) => {
  res.sendFile(path.basename(req.params.name), { root: UPLOADS });
});

app.get("/ping", (req, res) => {
  const host = String(req.query.host ?? "");
  if (!/^[a-z0-9.-]{1,253}$/i.test(host)) return res.status(400).end();
  execFile("ping", ["-c", "1", host], (err, out) => res.send(out));
});

app.get("/me", (req, res) => {
  const user = jwt.verify(String(req.headers.authorization).slice(7), process.env.JWT_SECRET!, {
    algorithms: ["HS256"],
    issuer: "api.example.com",
  });
  res.json(user);
});

app.post("/login", (req, res) => {
  const token = crypto.randomBytes(32).toString("base64url");
  res.cookie("sid", token, { httpOnly: true, secure: true, sameSite: "lax" });
  res.json({ ok: true, message: "Invalid password or token provided" });
});

app.get("/search", async (req, res) => {
  const rows = await db.query("SELECT * FROM users WHERE name = $1", [req.query.q]);
  const re = /select/.exec(String(req.query.q));
  res.json({ rows, re });
});

app.listen(Number(process.env.PORT ?? 3000));
