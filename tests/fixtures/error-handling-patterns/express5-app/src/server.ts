import express, { type NextFunction, type Request, type Response } from "express";
import { logger } from "./logger";
import { HttpError, toProblem } from "./errors";

const app = express();

app.get("/users/:id", async (req, res) => {
  const user = await db.users.find(req.params.id);
  if (!user) throw new HttpError(404, "User not found");
  res.json(user);
});

app.use((err: unknown, req: Request, res: Response, _next: NextFunction) => {
  const problem = toProblem(err, req);
  if (problem.status >= 500) logger.error({ err, reqId: req.id }, "request failed");
  res.status(problem.status).type("application/problem+json").json(problem);
});

process.on("unhandledRejection", (reason) => {
  logger.fatal({ err: reason }, "unhandled rejection");
  shutdown(1);
});
process.on("uncaughtException", (err) => {
  logger.fatal({ err }, "uncaught exception");
  shutdown(1);
});

app.listen(Number(process.env.PORT ?? 3000));
