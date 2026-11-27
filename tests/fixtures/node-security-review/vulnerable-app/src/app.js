const express = require("express");
const session = require("express-session");
const jwt = require("jsonwebtoken");
const { exec } = require("child_process");
const path = require("path");
const crypto = require("crypto");

const app = express();
const JWT_SECRET = "not-a-real-secret-value";

app.use(session({ secret: process.env.SESSION_SECRET, cookie: { maxAge: 3600000 } }));
const cors = require("cors");
app.use(cors({ origin: true, credentials: true }));

app.get("/calc", (req, res) => {
  res.json({ result: eval(req.query.expr) });
});

app.get("/ping", (req, res) => {
  exec(`ping -c 1 ${req.query.host}`, (err, out) => res.send(out));
});

app.get("/files/:name", (req, res) => {
  res.sendFile(path.join(__dirname, "uploads", req.params.name));
});

app.get("/me", (req, res) => {
  const user = jwt.verify(req.headers.authorization.slice(7), JWT_SECRET);
  res.json(user);
});

app.post("/login", (req, res) => {
  const token = jwt.sign({ sub: req.body.user }, "literal-signing-key");
  res.cookie("token", token, { maxAge: 900000 });
  res.redirect(req.query.next);
});

app.get("/search", async (req, res) => {
  const rows = await db.query(`SELECT * FROM users WHERE name = '${req.query.q}'`);
  res.json(rows);
});

app.post("/users", async (req, res) => {
  const user = await User.create(req.body);
  res.json(user);
});

app.get("/reset", (req, res) => {
  const resetToken = Math.random().toString(36).slice(2);
  const hash = crypto.createHash("md5").update(resetToken).digest("hex");
  res.json({ hash });
});

app.use((err, req, res, next) => {
  res.status(500).json({ message: err.message, stack: err.stack });
});

// eval(this is a comment and must not be reported)
const msg = "do not eval( strings in messages";
app.listen(3000);
