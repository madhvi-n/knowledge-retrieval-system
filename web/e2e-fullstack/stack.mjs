// Starts everything the full-stack browser test needs and keeps it running until stopped:
// a clean database, the API, the worker (with the offline stand-in model, no keys), and the built web app.
import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const root = resolve(import.meta.dirname, "../..");
const python = process.env.PYTHON ?? (existsSync(join(root, ".venv/bin/python")) ? join(root, ".venv/bin/python") : "python");
const dbUrl = process.env.E2E_DATABASE_URL ?? `postgresql+psycopg://${process.env.USER ?? "postgres"}@localhost:5432/retriv_e2e`;
const data = mkdtempSync(join(tmpdir(), "retriv-e2e-"));
const API = 8010;
const WEB = 4174;
const env = {
  ...process.env,
  PYTHONPATH: root,
  E2E_DATABASE_URL: dbUrl,
  DATABASE_URL: dbUrl,
  APP_ENV: "test", // in-memory rate limits and cache: no Redis needed
  COOKIE_SECURE: "false",
  SECRET_KEY: "e2e-secret-key-not-for-real-use-0123456789",
  TOTP_ENCRYPTION_KEY: "ZmRzYWZkc2Zkc2Zkc2Zkc2Zkc2Zkc2Zkc2Zkc2Zkc2Y=",
  MODEL_PROVIDER: "fake",
  FILE_STORE_DIR: join(data, "files"),
  INDEX_DIR: join(data, "index"),
  ARGON2_MEMORY_KIB: "1024",
  ARGON2_TIME_COST: "1",
  LOGIN_ATTEMPTS_PER_MINUTE: "1000", // the story signs in many times from one address
  API_URL: `http://localhost:${API}`,
};

const prep = spawnSync(python, ["web/e2e-fullstack/prepare.py"], { cwd: root, env, stdio: "inherit" });
if (prep.status !== 0) process.exit(prep.status ?? 1);

const children = [
  spawn(python, ["-m", "uvicorn", "api.main:app", "--port", String(API)], { cwd: root, env, stdio: "inherit" }),
  spawn(python, ["-m", "worker.main"], { cwd: root, env, stdio: "inherit" }),
  spawn("npx", ["vite", "preview", "--port", String(WEB), "--strictPort"], { cwd: join(root, "web"), env, stdio: "inherit" }),
];
const stop = () => {
  children.forEach((c) => c.kill("SIGTERM"));
  process.exit(0);
};
process.on("SIGTERM", stop);
process.on("SIGINT", stop);
children.forEach((c) => c.on("exit", (code) => code && console.error(`a stack process exited with ${code}`)));
