import { spawn } from "node:child_process";
import { resolve } from "node:path";

/** Where things go. Everything lives in FOLDER in the signed-in user's home on the VM, under its own project name. */
export const RESOURCE_GROUP = process.env.DEPLOY_RESOURCE_GROUP ?? "";
export const VM_NAME = process.env.DEPLOY_VM_NAME ?? "";
export const FOLDER = process.env.DEPLOY_FOLDER ?? "retriv";
export const PROJECT = process.env.COMPOSE_PROJECT_NAME ?? "retriv";
export const VM_PORT = 8081; // on the VM's loopback only
export const TUNNEL_PORT = 18081; // on this machine
export const REPO_ROOT = resolve(import.meta.dirname, "../..");

if (!RESOURCE_GROUP || !VM_NAME) throw new Error("set DEPLOY_RESOURCE_GROUP and DEPLOY_VM_NAME to the Azure resource group and VM to deploy to");
if (!/^[A-Za-z0-9._()-]+$/.test(RESOURCE_GROUP) || !/^[A-Za-z0-9._-]+$/.test(VM_NAME)) throw new Error("unsafe resource group or VM name");
if (!/^[A-Za-z0-9_][A-Za-z0-9._-]*$/.test(FOLDER) || !/^[a-z0-9][a-z0-9_-]*$/.test(PROJECT)) throw new Error("unsafe folder or project name");

const sshArgs = (remote: string[], options: string[] = []) => [
  "ssh", "vm", "--resource-group", RESOURCE_GROUP, "--name", VM_NAME, "--",
  "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=30", ...options, ...remote,
];

export interface Outcome {
  code: number;
  out: string;
  err: string;
}

/** Run a shell script on the VM. The script goes in on standard input; `input` is not used for secrets here. */
export function onVm(script: string, opts: { timeoutMs?: number; show?: boolean } = {}): Promise<Outcome> {
  return spawnAz(sshArgs(["bash", "-s"]), script, opts);
}

/** Run a fixed command with `input` as its standard input (used to hand over a secret without it being echoed). */
export function onVmWithInput(command: string, input: string, opts: { timeoutMs?: number } = {}): Promise<Outcome> {
  return spawnAz(sshArgs([command]), input, opts);
}

function spawnAz(args: string[], input: string, opts: { timeoutMs?: number; show?: boolean }): Promise<Outcome> {
  return new Promise((resolveOutcome, reject) => {
    const child = spawn("az", args, { stdio: ["pipe", "pipe", "pipe"] });
    let out = "";
    let err = "";
    const timer = opts.timeoutMs ? setTimeout(() => child.kill("SIGKILL"), opts.timeoutMs) : null;
    child.stdout.on("data", (d: Buffer) => {
      out += d.toString();
      if (opts.show) process.stdout.write(d);
    });
    child.stderr.on("data", (d: Buffer) => {
      err += d.toString();
    });
    child.on("error", reject);
    child.on("close", (code) => {
      if (timer) clearTimeout(timer);
      resolveOutcome({ code: code ?? 1, out, err: clean(err) });
    });
    child.stdin.on("error", () => undefined);
    child.stdin.end(input);
  });
}

/** az prints a notice about the ssh extension on every call; it is noise. */
const clean = (text: string) => text.split("\n").filter((l) => !/^WARNING: On May 21st|^Transferred:|^Bytes per second/.test(l)).join("\n").trim();

/** Copy this repository into FOLDER on the VM as a tar stream over az ssh. Excludes secrets and bulk. */
export function copyCode(): Promise<Outcome> {
  const excludes = [
    ".git", ".venv", "node_modules", "web/dist", "web/test-results", "web/playwright-report", "web/.deploy", ".env",
    "deploy/vm/.env", "docs/images", "evals/images", "__pycache__", ".DS_Store", ".pytest_cache", ".mypy_cache", ".ruff_cache",
  ].flatMap((e) => ["--exclude", e]);
  return new Promise((resolveOutcome, reject) => {
    const tar = spawn("tar", ["czf", "-", ...excludes, "-C", REPO_ROOT, "."], { env: { ...process.env, COPYFILE_DISABLE: "1" } });
    const az = spawn("az", sshArgs([`mkdir -p ~/${FOLDER} && tar xzf - -C ~/${FOLDER}`]), { stdio: ["pipe", "pipe", "pipe"] });
    let err = "";
    tar.stdout.pipe(az.stdin);
    az.stderr.on("data", (d: Buffer) => (err += d.toString()));
    tar.on("error", reject);
    az.on("error", reject);
    az.on("close", (code) => resolveOutcome({ code: code ?? 1, out: "", err: clean(err) }));
  });
}

/** Open an SSH tunnel to the web app on the VM. Returns a function that closes it. */
export async function openTunnel(): Promise<() => void> {
  const child = spawn("az", sshArgs([], ["-N", "-o", "ExitOnForwardFailure=yes", "-L", `${TUNNEL_PORT}:127.0.0.1:${VM_PORT}`]), { stdio: "ignore" });
  const net = await import("node:net");
  const deadline = Date.now() + 90_000;
  while (Date.now() < deadline) {
    const open = await new Promise<boolean>((r) => {
      const s = net.connect(TUNNEL_PORT, "127.0.0.1");
      s.on("connect", () => { s.destroy(); r(true); });
      s.on("error", () => r(false));
    });
    if (open) return () => child.kill();
    await new Promise((r) => setTimeout(r, 1500));
  }
  child.kill();
  throw new Error("the SSH tunnel did not come up");
}
