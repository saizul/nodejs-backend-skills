// PM2 ecosystem file. Start: pm2 start ecosystem.config.cjs --env production
// Zero-downtime reload: pm2 reload ecosystem.config.cjs --env production
module.exports = {
  apps: [
    {
      name: "api",
      script: "dist/server.js",
      cwd: "/srv/api/current",
      exec_mode: "cluster",
      instances: "max",                 // one process per CPU core; or a number
      node_args: "--enable-source-maps",
      max_memory_restart: "512M",
      kill_timeout: 15000,              // > graceful shutdown timeout (default is 1600 ms)
      wait_ready: true,                 // app calls process.send?.("ready") after listen()
      listen_timeout: 10000,
      watch: false,
      merge_logs: true,
      time: true,
      env_production: {
        NODE_ENV: "production",
        PORT: "3000",
      },
      // Secrets: load them from a file the app reads (node --env-file) or the environment
      // of the PM2 daemon, never commit them here.
    },
    {
      name: "worker",
      script: "dist/worker.js",
      exec_mode: "fork",
      instances: 2,
      kill_timeout: 60000,              // let active jobs finish (worker.close())
      env_production: { NODE_ENV: "production" },
    },
  ],
};
