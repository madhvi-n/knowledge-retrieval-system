import { spawnSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";

import { expect, test } from "@playwright/test";

import { copyCode, FOLDER, onVm, onVmWithInput, openTunnel, PROJECT, TUNNEL_PORT, VM_PORT } from "./vm";

const down = process.env.DEPLOY_ACTION === "down";
const ADMIN_EMAIL = process.env.DEPLOY_ADMIN_EMAIL ?? "admin@example.com";
const SECRETS_DIR = resolve(import.meta.dirname, "../.deploy");
const PASSWORD_FILE = resolve(SECRETS_DIR, "admin-password.txt");
const compose = `cd ~/${FOLDER}/deploy/vm && sudo docker compose -p ${PROJECT}`;

// What other people run on this machine must be exactly as we found it.
const otherApps = "sudo docker ps --format '{{.ID}} {{.Names}} {{.Status}}' | grep -v '^[^ ]* " + PROJECT + "-' | sed 's/Up [^(]*//' | sort";
let before = "";

test.describe.configure({ mode: "serial" });

test("note what else is running on the VM, so we can prove we left it alone", async () => {
  const r = await onVm(`${otherApps}; echo "--- ports"; sudo ss -ltn | awk '{print $4}' | grep -E ':(80|443|${VM_PORT})$' | sort -u`, { timeoutMs: 90_000 });
  expect(r.code, r.err).toBe(0);
  before = r.out.split("--- ports")[0].trim();
  console.log("other apps already on the VM (not touched):\n" + (before || "(none)"));
});

test.describe("remove", () => {
  test.skip(!down, "set DEPLOY_ACTION=down to remove my containers and my folder");
  test("stop and delete only my own containers, volumes and folder", async () => {
    // This deletes the database, every uploaded file and the .env (the only copy of the two-step encryption key).
    expect(
      process.env.DEPLOY_CONFIRM,
      `this deletes ~/${FOLDER} and all its data: set DEPLOY_CONFIRM=${FOLDER} to confirm`,
    ).toBe(FOLDER);
    // A last backup goes beside the folder, not in it, so it survives. DEPLOY_SKIP_BACKUP=1 skips it.
    const backup = process.env.DEPLOY_SKIP_BACKUP === "1" ? "echo 'skipping the last backup (asked to)'" : `if [ -x ~/${FOLDER}/retriv.sh ] && [ -s ~/${FOLDER}/state/current ]; then
  ~/${FOLDER}/retriv.sh backup
  (umask 077; mkdir -p ~/${FOLDER}-final-backup)
  mv ~/${FOLDER}/backups/* ~/${FOLDER}-final-backup/
  echo "last backup kept in ~/${FOLDER}-final-backup (outside the folder)"
else
  echo "nothing deployed through retriv.sh, so no backup can be taken" >&2
  exit 3
fi`;
    const r = await onVm(`set -e
${backup}
if [ -d ~/${FOLDER}/deploy/vm ]; then ${compose} down -v --remove-orphans; fi
rm -rf ~/${FOLDER}
echo removed`, { timeoutMs: 10 * 60_000, show: true });
    expect(r.code, r.err + " (set DEPLOY_SKIP_BACKUP=1 to remove without a backup)").toBe(0);
  });
});

test.describe("deploy", () => {
  test.skip(down, "removing instead of deploying");

  test(`create my folder ~/${FOLDER} on the VM`, async () => {
    const r = await onVm(`set -e; mkdir -p ~/${FOLDER}; ls -ld ~/${FOLDER}; sudo docker --version`);
    expect(r.code, r.err).toBe(0);
    expect(r.out).toContain(FOLDER);
  });

  test("copy the code into it", async () => {
    test.setTimeout(15 * 60_000);
    const r = await copyCode();
    expect(r.code, r.err).toBe(0);
    const check = await onVm(`test -f ~/${FOLDER}/deploy/vm/docker-compose.yml && test -f ~/${FOLDER}/Dockerfile && echo present`);
    expect(check.out).toContain("present");
  });

  test("write the settings file with new secrets the first time (nothing is printed)", async () => {
    const r = await onVm(`set -e
cd ~/${FOLDER}/deploy/vm
umask 077
if [ ! -f .env ]; then
  cp .env.example .env
  sed -i "s|^SECRET_KEY=.*|SECRET_KEY=$(openssl rand -hex 32)|; s|^TOTP_ENCRYPTION_KEY=.*|TOTP_ENCRYPTION_KEY=$(openssl rand -base64 32 | tr '+/' '-_')|; s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$(openssl rand -hex 24)|; s|^REDIS_PASSWORD=.*|REDIS_PASSWORD=$(openssl rand -hex 24)|" .env
  chmod 600 .env
  echo "created .env"
else
  echo "kept the existing .env (its secrets are unchanged)"
fi
grep -q '^REDIS_PASSWORD=.' .env || { printf 'REDIS_PASSWORD=%s\\n' "$(openssl rand -hex 24)" >> .env; echo "added a Redis password"; }
grep -q '^RUNTIME_DB_PASSWORD=.' .env || { printf 'RUNTIME_DB_PASSWORD=%s\\n' "$(openssl rand -hex 24)" >> .env; echo "added a database login password"; }
grep -c '^POSTGRES_PASSWORD=.\\+' .env >/dev/null && echo "secrets present"`);
    expect(r.code, r.err).toBe(0);
    console.log(r.out.trim());
  });

  test("choose the models: Claude if a key was given, otherwise the stand-in (nothing is spent)", async () => {
    const key = process.env.ANTHROPIC_API_KEY;
    if (key) {
      const store = await onVmWithInput(`umask 077; cat > ~/${FOLDER}/deploy/vm/.anthropic-key`, key);
      expect(store.code, store.err).toBe(0);
      const set = await onVm(`set -e; cd ~/${FOLDER}/deploy/vm
grep -v '^ANTHROPIC_API_KEY=\\|^ANSWER_PROVIDER=' .env > .env.new
printf 'ANTHROPIC_API_KEY=%s\\nANSWER_PROVIDER=anthropic\\n' "$(cat .anthropic-key)" >> .env.new
mv .env.new .env; chmod 600 .env; rm -f .anthropic-key; echo "Claude key stored on the VM only"`);
      expect(set.code, set.err).toBe(0);
      console.log(set.out.trim());
    } else {
      const set = await onVm(`set -e; cd ~/${FOLDER}/deploy/vm
grep -v '^ANSWER_PROVIDER=\\|^ANTHROPIC_API_KEY=' .env > .env.new
printf 'ANSWER_PROVIDER=fake\\nANTHROPIC_API_KEY=\\n' >> .env.new
mv .env.new .env; chmod 600 .env; echo "no Claude key given: answers use the offline stand-in"`);
      expect(set.code, set.err).toBe(0);
      console.log(set.out.trim());
    }
  });

  test(`the port ${VM_PORT} on the VM is free, or already mine`, async () => {
    const r = await onVm(`sudo ss -ltnp | grep ':${VM_PORT} ' || echo free`);
    expect(r.out.includes("free") || r.out.includes(`${PROJECT}`) || r.out.includes("docker-proxy"), r.out).toBe(true);
    if (!r.out.includes("free")) {
      const mine = await onVm(`sudo docker ps --filter name=${PROJECT}-web --format '{{.Ports}}' | grep -c ${VM_PORT} || true`);
      expect(Number(mine.out.trim() || "0"), `port ${VM_PORT} is used by something that is not this deployment`).toBeGreaterThan(0);
    }
  });

  test("build the images on the VM and start my containers", async () => {
    test.setTimeout(55 * 60_000);
    const r = await onVm(`set -e; ${compose} up -d --build 2>&1 | tail -n 40`, { timeoutMs: 50 * 60_000, show: true });
    expect(r.code, r.err + r.out.slice(-1500)).toBe(0);
  });

  test("the API reports healthy", async () => {
    const r = await onVm(`${compose} ps --format '{{.Service}} {{.Health}} {{.Status}}'; for i in $(seq 1 60); do ${compose} ps api --format '{{.Health}}' | grep -q healthy && echo HEALTHY && exit 0; sleep 5; done; ${compose} logs --tail 40 api; exit 1`, { timeoutMs: 8 * 60_000 });
    expect(r.out, r.err).toContain("HEALTHY");
    console.log(r.out.replace("HEALTHY", "").trim());
  });

  test("create the admin account, with a generated password kept only on this machine", async () => {
    mkdirSync(SECRETS_DIR, { recursive: true });
    if (!existsSync(PASSWORD_FILE)) writeFileSync(PASSWORD_FILE, `${randomBytes(18).toString("base64url")} Retriv-${randomBytes(3).toString("hex")}`, { mode: 0o600 });
    const password = readFileSync(PASSWORD_FILE, "utf8").trim();
    const r = await onVmWithInput(`${compose} exec -T api python -m api.users create-admin --email '${ADMIN_EMAIL}' --name 'Deploy Admin' --password-stdin`, password, { timeoutMs: 3 * 60_000 });
    const text = r.out + r.err;
    expect(text.includes("Created admin") || text.includes("already exists"), text).toBe(true);
    expect(text).not.toContain(password);
    console.log(`admin: ${ADMIN_EMAIL}; password saved in web/.deploy/admin-password.txt`);
  });

  test("open it through an SSH tunnel and run the browser checks against the real deployment", async () => {
    test.setTimeout(20 * 60_000);
    const password = readFileSync(PASSWORD_FILE, "utf8").trim();
    const close = await openTunnel();
    try {
      const run = spawnSync("npx", ["playwright", "test", "-c", "playwright.remote.config.ts"], {
        cwd: resolve(import.meta.dirname, ".."),
        env: { ...process.env, REMOTE_URL: `http://localhost:${TUNNEL_PORT}`, REMOTE_ADMIN_EMAIL: ADMIN_EMAIL, REMOTE_ADMIN_PASSWORD: password, REMOTE_ASK: "1" },
        encoding: "utf8",
        timeout: 15 * 60_000,
      });
      console.log((run.stdout ?? "").split("\n").filter((l) => /✓|✘|passed|failed|skipped/.test(l)).join("\n"));
      expect(run.status, (run.stdout ?? "").slice(-2500) + (run.stderr ?? "")).toBe(0);
    } finally {
      close();
    }
  });
});

test("the other apps on the VM are exactly as we found them", async () => {
  test.skip(!before && !down, "nothing was recorded");
  const r = await onVm(otherApps, { timeoutMs: 90_000 });
  expect(r.code, r.err).toBe(0);
  expect(r.out.trim()).toBe(before);
});
