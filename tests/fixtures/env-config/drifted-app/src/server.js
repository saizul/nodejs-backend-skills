const port = process.env.PORT || 3000;
const { REDIS_URL, SMTP_HOST: smtpHost } = process.env;
const secret = process.env.JWT_SECRET || "dev-secret-do-not-use";
const mode = process.env["NODE_ENV"];
const region = process.env.awsRegion;
