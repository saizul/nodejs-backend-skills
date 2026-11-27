const express = require("express");
const pino = require("pino");
const { NodeSDK } = require("@opentelemetry/sdk-node");
const { getNodeAutoInstrumentations } = require("@opentelemetry/auto-instrumentations-node");

const sdk = new NodeSDK({ instrumentations: [getNodeAutoInstrumentations()] });
sdk.start();

const logger = pino({ level: "debug", transport: { target: "pino-pretty" } });
const app = express();

app.post("/login", (req, res) => {
  logger.info({ body: req.body }, "login attempt");
  logger.debug({ password: req.body.password }, "checking");
  console.log("headers", req.headers);
  logger.info(`user ${req.body.email} logged in`);
  logger.info("token refreshed for user");
  res.end();
});

async function charge(order) {
  try {
    await provider.charge(order);
  } catch (err) {
    logger.error("charge failed", err);
    logger.error(err.message);
    console.error(`charge failed: ${err}`);
  }
}

app.listen(3000);
