const { Queue, Worker, QueueScheduler } = require("bullmq");
const IORedis = require("ioredis");

const connection = new IORedis(process.env.REDIS_URL);
const emailQueue = new Queue("email");
const scheduler = new QueueScheduler("email", { connection });

async function signup(req, res) {
  await emailQueue.add("welcome", req.body);
  await emailQueue.add("digest", { userId: req.user.id }, { repeat: { pattern: "0 8 * * *" } });
  await emailQueue.add("retry-me", { userId: req.user.id }, { attempts: 5 });
  const list = [1, 2, 3];
  list.add?.(4);
  res.status(202).end();
}

new Worker("email", async (job) => sendEmail(job.data), { connection, concurrency: 500 });
