# Background job patterns

## What belongs in a job

Move work out of the request when it is slow (>200-500 ms), can fail transiently (email,
webhooks, third-party APIs), is CPU-heavy (images, PDFs, exports), or must be retried.
Keep in the request: validation, the write that defines success, and returning 202 with
a job/resource id the client can poll.

## Retries

- `attempts` + exponential `backoff`; 5-8 attempts over minutes covers most outages.
- Throw `UnrecoverableError` for permanent failures (validation, 404, 4xx from the API) so
  they are not retried.
- Respect `Retry-After` from APIs: catch 429, then `await job.moveToDelayed(Date.now() + ms, token)`
  and `throw new DelayedError()` (processor signature `(job, token)`).
- Retries replay the whole processor: everything before the failure runs again, so make
  each step idempotent or record progress (`job.updateData({...job.data, step: 2})`).

## Idempotency (exactly-once effects on at-least-once delivery)

Jobs can run more than once: retries, stalled-job recovery after a crash, duplicate
enqueues. Protect side effects:

1. **Deterministic jobId** for dedupe at enqueue: `jobId: \`receipt-${orderId}\``. A job
   with an existing id is ignored while it exists (completed jobs count until removed,
   so keep `removeOnComplete` age longer than the dedupe window). BullMQ also offers
   `deduplication: { id, ttl }`.
2. **Idempotency key at the provider**: Stripe `Idempotency-Key`, email provider keys.
3. **Processed table**: `INSERT ... ON CONFLICT DO NOTHING` on a unique key before or in
   the same transaction as the effect; skip if it already exists.
4. **Upserts** instead of inserts for writes.

## Enqueue reliably: the transactional outbox

`await db.insert(order); await queue.add(...)` loses the job if the process dies between
the two lines, and enqueues a job for a rolled-back order if done inside the transaction.
For must-not-lose jobs:

1. In the same DB transaction as the business write, insert into `outbox(id, type, payload, created_at, sent_at)`.
2. A relay (small worker or cron) reads unsent rows, `queue.add(type, payload, { jobId: outbox.id })`,
   marks `sent_at`. The jobId makes re-sends harmless.

## Dead letters and replay

BullMQ keeps failed jobs in the `failed` set (`removeOnFail` controls how long). That is
your dead-letter queue:

```ts
const failed = await queue.getFailed(0, 100);
for (const job of failed) await job.retry();          // after fixing the cause
```

Alert on permanent failures (`failed` event where `attemptsMade >= opts.attempts`), and
on queue depth (`await queue.getJobCounts('wait', 'delayed', 'failed')`).

## Concurrency and rate limits

- `concurrency` per worker process; total = workers x concurrency. Keep it below the DB
  pool size and the downstream API's limits.
- `limiter: { max, duration }` is global for the queue across workers.
- CPU-bound processors: run them as sandboxed processors (pass a file path to `Worker`)
  or worker threads (`useWorkerThreads: true`) so they do not block the event loop.

## Scheduling

- BullMQ 5.16+: `queue.upsertJobScheduler(id, { pattern: '0 8 * * *', tz }, template)`;
  it is idempotent, so calling it on every deploy is safe. Remove with `removeJobScheduler(id)`.
- Do not use `setInterval`/node-cron in web processes for important schedules: with N
  replicas it runs N times.

## Graceful shutdown

On SIGTERM: stop taking new jobs and wait for active ones with `await worker.close()`,
then close queues and Redis. Give the platform enough time (`stopGracePeriod`/
`terminationGracePeriodSeconds`/`kill_timeout`) for your longest job, or make long jobs
resumable. Jobs whose worker dies are detected as stalled and retried (counts toward
`maxStalledCount`, default 1).

## Redis

- `maxmemory-policy noeviction` (BullMQ requires it; evicting keys corrupts queues).
- Persistence on (AOF `everysec`) if jobs must survive a Redis restart.
- Separate Redis (or DB index is not enough) from your cache, so cache eviction settings
  do not affect queues.

## Observability

- Log `jobId`, `name`, `attemptsMade`, duration; propagate the request id / trace context
  in job data (`logging-and-tracing`).
- Dashboards: Bull Board (`@bull-board/express`), Taskforce.sh, or metrics from
  `queue.getJobCounts()` exported to Prometheus.
- Protect dashboards with auth; they can retry and delete jobs.

## Alternatives

| Need | Option |
| --- | --- |
| Already on Postgres, moderate volume, transactional enqueue | pg-boss, Graphile Worker |
| Cloud-managed | AWS SQS + Lambda/consumer, Google Cloud Tasks / Pub/Sub |
| Long-running workflows with state | Temporal, Inngest, Trigger.dev |
