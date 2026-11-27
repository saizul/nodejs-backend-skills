# Profiling workflow

Always profile a production build (`NODE_ENV=production`, compiled JS) under a load that
reproduces the problem. Never profile production servers serving real users without approval.

## 1. Reproduce with autocannon

```bash
npx autocannon -c 50 -d 30 -w 5 http://localhost:3000/products --json > run.json   # -w 5: warm-up seconds
npx autocannon -c 20 -d 30 -m POST -H 'content-type: application/json' \
  -b '{"sku":"A1","qty":1}' http://localhost:3000/orders --json > orders.json
```

- Use a realistic dataset (row counts, payload sizes) and the same Node major as production.
- Run the load generator on a different machine (or at least different cores) for real numbers.
- `-c` connections: start near expected concurrency; raising it beyond saturation only adds queueing.
- Check the response first: `curl -i` the URL; a fast 401 is not a benchmark.

## 2. Decide which tool

| Symptom | Tool |
| --- | --- |
| High CPU, low throughput | CPU profile: `node --cpu-prof`, `0x`, `clinic flame` |
| Latency spikes, event loop delay high | `clinic doctor`, then a CPU profile around the spike |
| Low CPU but slow (waiting) | `clinic bubbleprof`, OpenTelemetry traces, DB slow query log |
| Memory grows over time | `--heap-prof`, heap snapshots (`--heapsnapshot-signal=SIGUSR2`), compare two snapshots |
| GC pauses | `node --trace-gc`, check heap size vs `--max-old-space-size` |

## 3. Built-in V8 profiles (no extra installs)

```bash
node --cpu-prof --cpu-prof-dir=./profiles dist/server.js     # stop with Ctrl+C after the load run
node --heap-prof --heap-prof-dir=./profiles dist/server.js
node --heapsnapshot-signal=SIGUSR2 dist/server.js & kill -USR2 <pid>
```

Open `.cpuprofile` in Chrome DevTools (Performance tab > Load profile) or https://www.speedscope.app
(offline: `npx speedscope file.cpuprofile`). Look for wide frames in your code, `JSON.parse`/
`stringify` of big payloads, regex, `crypto.*Sync`, `bcrypt` sync, template rendering, ORMs hydrating thousands of rows.

## 4. Clinic.js and 0x

```bash
npm i -g clinic 0x
clinic doctor --autocannon [ -c 50 -d 20 /products ] -- node dist/server.js
clinic flame  --autocannon [ -c 50 -d 20 /products ] -- node dist/server.js
clinic bubbleprof --autocannon [ -c 20 -d 20 /orders ] -- node dist/server.js
0x -o -- node dist/server.js       # then run autocannon from another shell, Ctrl+C to render
```

Clinic.js is no longer actively developed; it still works on many Node versions, but if
it fails on yours, use `--cpu-prof` and 0x, which follow V8 directly.

## 5. Change one thing, measure again

Record the before run, change one thing, run the same command, compare:

```bash
python3 scripts/autocannon_summary.py after.json --baseline before.json --max-regression 5
```

Keep the JSON files next to the PR so reviewers can see the numbers.

## Common fixes, in the order they usually pay off

1. **Database**: missing index (check `EXPLAIN ANALYZE`), N+1 queries, selecting unused
   columns, no pagination, pool too small for concurrency (`pg` default max 10).
2. **Blocking the event loop**: sync crypto (`pbkdf2Sync`, `bcrypt.hashSync`), big
   `JSON.stringify`, catastrophic regex, `fs.*Sync` in request paths; move heavy CPU to a
   worker thread (`piscina`) or a job queue (`background-jobs`).
3. **Outgoing HTTP**: reuse connections (undici/fetch keep alive by default; Node `http`
   Agent `keepAlive: true` is default since Node 19), set timeouts, parallelise independent calls.
4. **Serialization**: Fastify response schemas (fast-json-stringify), smaller payloads,
   compression at the proxy rather than in Node.
5. **Caching**: HTTP caching headers, Redis for expensive reads with explicit TTL and invalidation.
6. **Logging**: synchronous or pretty logging in production, debug level under load.
7. **Process model**: one process per core (cluster/PM2 cluster/k8s replicas); set
   `--max-old-space-size` below the container memory limit.
