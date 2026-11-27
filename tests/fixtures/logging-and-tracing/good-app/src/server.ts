import express from "express";
import { pinoHttp } from "pino-http";
import { randomUUID } from "node:crypto";
import { logger } from "./logger";

const app = express();
app.use(
  pinoHttp({
    logger,
    genReqId: (req, res) => {
      const id = (req.headers["x-request-id"] as string) ?? randomUUID();
      res.setHeader("x-request-id", id);
      return id;
    },
  }),
);

app.post("/orders", async (req, res) => {
  const order = await createOrder(req.body);
  req.log.info({ orderId: order.id, userId: order.userId }, "order created");
  res.status(201).json(order);
});

app.use((err, req, res, next) => {
  req.log.error({ err }, "request failed");
  res.status(500).json({ title: "Internal Server Error", status: 500, requestId: req.id });
});

app.listen(Number(process.env.PORT ?? 3000), () => logger.info({ port: process.env.PORT }, "listening"));
