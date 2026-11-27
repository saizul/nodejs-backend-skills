import { Queue, Worker, QueueEvents } from "bullmq";
import IORedis from "ioredis";
import { logger } from "./logger";

const connection = new IORedis(process.env.REDIS_URL!, { maxRetriesPerRequest: null });

export const emailQueue = new Queue("email", {
  connection,
  defaultJobOptions: {
    attempts: 5,
    backoff: { type: "exponential", delay: 1000 },
    removeOnComplete: { age: 86400, count: 1000 },
    removeOnFail: { age: 7 * 86400 },
  },
});

export async function enqueueWelcome(userId: string) {
  await emailQueue.add("welcome", { userId }, { jobId: `welcome-${userId}` });
}

await emailQueue.upsertJobScheduler("daily-digest", { pattern: "0 8 * * *", tz: "UTC" }, { name: "digest", data: {} });

export const worker = new Worker("email", async (job) => processEmail(job), { connection, concurrency: 10 });
worker.on("failed", (job, err) => logger.error({ err, jobId: job?.id, attempts: job?.attemptsMade }, "job failed"));
worker.on("error", (err) => logger.error({ err }, "worker error"));

export async function shutdown() {
  await worker.close();
  await emailQueue.close();
  await connection.quit();
}
