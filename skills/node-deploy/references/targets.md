# Deployment targets

## Docker / Compose

- Build: multi-stage (`assets/Dockerfile`): install with `npm ci`, build, `npm prune --omit=dev`,
  copy `node_modules` + `dist` into a slim runtime image, `USER node`, exec-form `CMD`.
- Base image: `node:<LTS>-bookworm-slim` (glibc, fewer surprises with native modules) or
  `-alpine` (smaller; musl can break some native packages). Distroless
  (`gcr.io/distroless/nodejs22-debian12:nonroot`) has no shell: smallest attack surface,
  harder debugging. Pin the major; rebuild weekly for OS patches; scan with Trivy/Grype.
- Signals: `docker stop` sends SIGTERM then SIGKILL after 10 s (`stop_grace_period` in Compose).
- Memory: set a container limit and `NODE_OPTIONS=--max-old-space-size=<~75% of limit in MB>`
  (Node 20+ reads cgroup limits, but explicit is predictable).

```yaml
# docker-compose.yml (excerpt)
services:
  api:
    image: ghcr.io/example/api:1.4.2
    env_file: .env.production        # not committed; or Docker secrets
    ports: ["127.0.0.1:3000:3000"]   # behind nginx/Caddy on the host
    restart: unless-stopped
    stop_grace_period: 30s
    read_only: true
    tmpfs: ["/tmp"]
    deploy:
      resources: { limits: { memory: 512M } }
    healthcheck:
      test: ["CMD", "node", "-e", "fetch('http://127.0.0.1:3000/healthz').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"]
      interval: 30s
      timeout: 3s
      retries: 3
```

## Kubernetes probes

```yaml
livenessProbe:  { httpGet: { path: /healthz, port: 3000 }, periodSeconds: 10, failureThreshold: 3 }
readinessProbe: { httpGet: { path: /readyz,  port: 3000 }, periodSeconds: 5,  failureThreshold: 2 }
startupProbe:   { httpGet: { path: /healthz, port: 3000 }, periodSeconds: 2,  failureThreshold: 30 }
terminationGracePeriodSeconds: 30
```

Liveness must not check dependencies (a DB outage would restart every pod). Readiness does.

## PM2

- `assets/ecosystem.config.cjs`: cluster mode for the API (one process per core), fork
  mode for workers, `kill_timeout` above your shutdown time, `wait_ready` + `process.send('ready')`.
- Deploy: `pm2 reload ecosystem.config.cjs --env production` (rolling, zero downtime in cluster mode).
- Boot: `pm2 startup systemd` then `pm2 save`.
- Logs: `pm2 install pm2-logrotate` or log to stdout under systemd/journald instead.
- Do not run PM2 inside Docker unless you need cluster mode there; one process per
  container plus replicas is simpler.

## systemd (no PM2)

- `assets/node-app.service`: dedicated system user, `Restart=on-failure`,
  `EnvironmentFile=` for secrets (mode 0640), `TimeoutStopSec` above shutdown time, sandboxing.
- Several instances: template unit `node-app@.service` with `Environment=PORT=300%i`,
  start `node-app@1 node-app@2`, load-balance with nginx.
- Logs: stdout goes to journald (`journalctl -u node-app -f -o cat`).
- Check hardening: `systemd-analyze security node-app`.

## Reverse proxy (nginx / Caddy) essentials

- TLS termination, HTTP/2, gzip/brotli, request size limit, timeouts.
- Forward `X-Forwarded-For`/`X-Forwarded-Proto`; set `app.set('trust proxy', 1)` (Express)
  or `trustProxy: 1` (Fastify) so client IPs and `secure` cookies work.
- `proxy_read_timeout` above your slowest endpoint; keep-alive to the upstream.
- Upstream keep-alive: Node `server.keepAliveTimeout` must exceed the proxy/LB idle timeout,
  otherwise you get sporadic 502s.

## Release checklist

- [ ] `npm ci` + tests + build in CI; image tagged with the git SHA and version
- [ ] Migrations run once per release (a job/init step), backwards compatible with the old version
- [ ] Health and readiness endpoints wired to the platform
- [ ] Graceful shutdown tested: `kill -TERM <pid>` during a load test drops zero requests
- [ ] Rollback is one command (previous image tag / `pm2 reload` previous release dir)
