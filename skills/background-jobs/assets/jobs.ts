// BullMQ 5 template: one queue, a worker with retries, idempotency and graceful shutdown.
// npm i bullmq ioredis
import { Queue, Worker, UnrecoverableError, type Job } from "bullmq";
import IORedis from "ioredis";

const REDIS_URL = process.env.REDIS_URL ?? "redis://localhost:6379";

// Producers can share one connection. Workers need maxRetriesPerRequest: null.
const producerConnection = new IORedis(REDIS_URL, { maxRetriesPerRequest: 3, enableOfflineQueue: false });
const workerConnection = () => new IORedis(REDIS_URL, { maxRetriesPerRequest: null });

export type SendEmailData = { userId: string; template: "welcome" | "receipt"; orderId?: string };

export const emailQueue = new Queue<SendEmailData>("email", {
  connection: producerConnection,
  defaultJobOptions: {
    attempts: 6,
    backoff: { type: "exponential", delay: 2_000 }, // 2s, 4s, 8s, 16s, 32s
    removeOnComplete: { age: 24 * 3600, count: 5_000 },
    removeOnFail: { age: 14 * 24 * 3600 }, // keep failures long enough to inspect and replay
  },
});

/** Producer: deterministic jobId = the same request never enqueues twice. */
export function enqueueReceipt(orderId: string, userId: string) {
  return emailQueue.add("receipt", { userId, orderId, template: "receipt" }, { jobId: `receipt-${orderId}` });
}

/** Processor: idempotent (checks a durable record before the side effect). */
async function processEmail(job: Job<SendEmailData>) {
  const key = job.id ?? `${job.name}-${job.data.userId}`;
  if (await db.sentEmails.exists(key)) return { skipped: true };        // already done on a previous attempt

  const user = await db.users.find(job.data.userId);                     // load fresh data; job holds ids only
  if (!user) throw new UnrecoverableError(`user ${job.data.userId} not found`); // do not retry

  const res = await mailer.send({ to: user.email, template: job.data.template, idempotencyKey: key });
  await db.sentEmails.insert({ key, providerId: res.id });              // record before returning
  return { providerId: res.id };
}

export function startEmailWorker(logger: { info: Function; error: Function }) {
  const worker = new Worker<SendEmailData>("email", processEmail, {
    connection: workerConnection(),
    concurrency: Number(process.env.EMAIL_CONCURRENCY ?? 10),
    limiter: { max: 50, duration: 1_000 }, // provider rate limit: 50 jobs/s across all workers
  });
  worker.on("failed", (job, err) => {
    const final = job && job.attemptsMade >= (job.opts.attempts ?? 1);
    logger.error({ err, jobId: job?.id, attempt: job?.attemptsMade, final }, final ? "job failed permanently" : "job failed, will retry");
  });
  worker.on("error", (err) => logger.error({ err }, "worker error"));

  let closing = false;
  const shutdown = async (signal: string) => {
    if (closing) return;
    closing = true;
    logger.info({ signal }, "closing worker (waiting for active jobs)");
    const force = setTimeout(() => process.exit(1), 30_000);
    force.unref();
    await worker.close();
    await emailQueue.close();
    await producerConnection.quit();
    process.exit(0);
  };
  process.once("SIGTERM", () => void shutdown("SIGTERM"));
  process.once("SIGINT", () => void shutdown("SIGINT"));
  return worker;
}

// Recurring job, idempotent across deploys and multiple instances (BullMQ 5.16+):
// await emailQueue.upsertJobScheduler("daily-digest", { pattern: "0 8 * * *", tz: "Europe/London" },
//   { name: "digest", data: { userId: "all", template: "welcome" } });

declare const db: any;
declare const mailer: any;
