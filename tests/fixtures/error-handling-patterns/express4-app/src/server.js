const express = require("express");
const app = express();

app.get("/users/:id", async (req, res) => {
  const user = await db.users.find(req.params.id);
  res.json(user);
});

app.get("/safe", async (req, res, next) => {
  try {
    res.json(await db.list());
  } catch (err) {
    next(err);
  }
});

app.get("/wrapped", asyncHandler(async (req, res) => {
  res.json(await db.list());
}));

app.post("/orders", async function (req, res) {
  try {
    await saveOrder(req.body);
  } catch {}
  res.status(201).end();
});

app.get("/report", async (req, res) => {
  sendReport().catch(() => {});
  res.status(500).json({ error: err.message });
});

function load() {
  return new Promise(async (resolve) => {
    resolve(await fetchThing());
  });
}

function fail() {
  throw "something broke";
}

process.on("uncaughtException", (err) => {
  console.error("oops", err);
});

app.listen(3000);
