const Fastify = require("fastify");
const app = Fastify({ logger: true });
app.get("/", async () => ({ hello: "world" }));
app.listen({ port: 3000 });
process.on("SIGTERM", () => process.exit(0));
