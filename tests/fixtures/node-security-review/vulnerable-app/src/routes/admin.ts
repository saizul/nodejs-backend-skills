import { verify } from "jsonwebtoken";
import https from "node:https";
import { spawn } from "node:child_process";
import _ from "lodash";

export function check(token: string, key: string) {
  return verify(token, key, { ignoreExpiration: true });
}

export const agent = new https.Agent({ rejectUnauthorized: false });

export function run(cmd: string) {
  return spawn(cmd, { shell: true });
}

export function settings(req: any, base: object) {
  return _.merge(base, req.body);
}

export function legacy(token: string) {
  const fn = new Function("a", "return a * 2");
  setTimeout("tick()", 1000);
  const allowed = new RegExp(req.query.pattern);
  return jwt.verify(token, process.env.PUB_KEY, { algorithms: ["none"] }); // nodeskills-ignore jwt.no_algorithms
}

export const apiKey = "aaaa-bbbb-cccc-dddd"; // nodeskills-ignore
