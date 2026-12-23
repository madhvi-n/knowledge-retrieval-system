# Status log

What broke and how we fixed it. Newest first. Add an entry whenever something breaks in a way worth remembering: CI failures, bad migrations, incidents, wrong turns.

Entry format: **what happened**, **cause**, **fix**, **commit**. Design choices belong in `docs/decisions.md`, not here.

---

## 2026-12-23 · First tagged release, rollout phase 1

### The Gemini eval run crashed, then hung, on a busy judge model
- **What happened:** the first Phase 5 run (Gemini 3.5 Flash-Lite, judged by gemini-3.8-flash) died twice on `503 UNAVAILABLE ... high demand` and kept none of the answers already scored. The third run indexed the corpus and then finished no question in an hour.
- **Cause:** a provider error from the judge was not a `JudgeError`, so it ended the whole run. Then gemini-3.8-flash stopped answering without failing: a probe call took 47 minutes to time out, because the client's timeout measures the gap between bytes and the server kept trickling them. Flash-Lite itself answered in under a second.
- **Fix:** the model judge asks again after 15 s and 45 s, then records a judge error for that one check and the run continues (with a test). The hang is not fixed: the Gemini client has no overall deadline per call, in the evals or in the app.
- **Commit:** this pull request
- **Watch for:** a Gemini call that stalls mid-stream holds its request with no limit. It needs a wall-clock deadline in `rag/providers/gemini.py`.

### CI on main failed on a Pillow advisory with no fix
- **What happened:** the `backend` job failed at `pip-audit` on every push after #42 (tests, lint and types all passed).
- **Cause:** GHSA-rr9w-vmjp-9cg9 (CVE-2026-137940) in Pillow 13.0.0, the newest release, so there was nothing to upgrade to. It affects `ImageMath` integer divide and modulo only; Pillow reaches us through faiss-cpu, huggingface-hub and onnxruntime, and Retriv never imports PIL.
- **Fix:** `--ignore-vuln GHSA-rr9w-vmjp-9cg9` in `ci.yml` and `security-weekly.yml`, with the reason in `docs/decisions.md`. A red `main` also blocks every tag, because deploy.yml checks CI on the tagged commit.
- **Commit:** `567ec40` (#43)
- **Watch for:** remove the ignore when Dependabot offers a fixed Pillow.

### v0.1.0 waited 39 hours for approval, and the Releases page stayed empty
- **What happened:** the v0.1.0 deploy built and scanned, then sat in "Deploy to production" from 21 Dec 13:55 to 23 Dec. The tag existed but GitHub showed no release.
- **Cause:** the `production` environment needs a reviewer, and nobody approved it. A Release is published only after a successful deploy, so no deploy meant no release. A release was then created by hand from the tag before the deploy ran, which briefly broke the rule that a release means the version ran in production.
- **Fix:** took a backup first, approved the run; it deployed, passed the outside health check, and the publish job filled the hand-made release with the run link and image digests. Added Actions > **release** (newest tag by default): a deployed tag gets a full release, an undeployed one a "not deployed yet" pre-release that the deploy promotes; rollback refuses pre-releases.
- **Commit:** `b80a482` (#44)
- **Watch for:** approve a queued deploy promptly, or reject it; the next tag queues behind it.

### Production had never been backed up
- **What happened:** `backups/` on vm2 held only an old Caddyfile copy: no database dump, no appdata archive, no cron job.
- **Cause:** backups ran only before a deploy that follows an earlier pipeline release, and the daily cron line in docs/deployment.md was never installed.
- **Fix:** ran `retriv.sh backup` and copied the pair off the VM (checksums match), and installed the 02:15 daily cron as the folder's owner. Copying backups to Blob storage is the next step of the Azure rollout.
- **Commit:** none (operations on vm2)

## 2026-12-21 · First pipeline deploys to the VM

### The public site answered 502 after a healthy deploy
- **What happened:** the first pipeline deploy went green, but the public address returned 502.
- **Cause:** another app's Caddy holds 80 and 443 and reaches our web container over a Docker network shared by hand on 12 Dec. Recreating the container dropped it from that network, which the Compose file does not name.
- **Fix:** `retriv.sh` rejoins the web container to `PROXY_NETWORK` (from `.env`) after every start; deploy and rollback now check `PROD_URL` from outside and fail if it does not answer 200.
- **Commit:** `2e85157`

### Redis would not start: "can't open the RDB file dump.rdb"
- **What happened:** the first pipeline deploy (run 50792238470) recreated the containers and Redis exited with Permission denied.
- **Cause:** the image's `/data` volume survived and held a `dump.rdb` from the older set-up (uid 999, mode 600), which Redis cannot read once all capabilities are dropped.
- **Fix:** Redis saves nothing, so it now runs with `--dir /tmp`.
- **Commit:** `6185a1f`

### The VM could not pull the private images
- **What happened:** the pull failed with "installation not allowed to Read organization package".
- **Cause:** the deploy job's token had only `contents: read`.
- **Fix:** added `packages: read` to the job.
- **Commit:** `40f6cbf`

### The deploy's Azure sign-in found no subscriptions
- **What happened:** the deploy job failed at sign-in with "No subscriptions found".
- **Cause:** the pipeline's Entra app has no Azure role, and only the subscription owner can grant one.
- **Fix:** deploy and rollback reach the VM over SSH as a dedicated deploy user with a key and a pinned host key; the pipeline needs no Azure role.
- **Commit:** `069cf31`

### The sources column covered the Ask page's header
- **What happened:** with the conversation list hidden, opening Sources moved over the header's buttons, New chat included.
- **Cause:** the hidden list was `display: none`, so the grid's columns shifted into its empty track.
- **Fix:** each column has its own track; between 1024 and 1280 pixels opening one side column closes the other. Two browser tests cover it.
- **Commit:** `91ea043`

## 2026-12-12 – 14 · Milestones 8 to 11

### Image scan failed on three critical issues in the web image
- **What happened:** Trivy failed the build on fixable critical issues in brotli and OpenSSL.
- **Fix:** the web image upgrades its system packages at build time.
- **Commit:** `61d004e`

### gitleaks flagged things that are not secrets
- **What happened:** CI failed on a Claude model id after the word "key" in docs/decisions.md, Azure's public Key Vault Secrets User role id in keyvault.bicep, and model checksums in models.lock.json; after the history rewrite the old ignore entries no longer matched.
- **Fix:** ignored each exact fingerprint only, and re-pointed the ignore list at the rewritten commit hashes.
- **Commits:** `87f2976`, `d749bdd`, `48f8043`, `1b67898`

### The evals job failed on Hugging Face rate limits
- **What happened:** fastembed's download of bge-small got 429 Too Many Requests on the shared runner.
- **Fix:** CI fetches the model in a retry loop, caches it, and runs the eval offline from the cache; the image build retries too.
- **Commit:** `efc0d5f`

### Image builds failed at pip install
- **What happened:** "No matching distribution found for cryptography", although the same install worked in a plain container.
- **Fix:** pip retries each download up to 10 times with a 60-second timeout.
- **Commit:** `30c5958`

### Flaky tests
- **Upload test:** compared stored bytes with a second generated Word file, whose timestamp could differ by a second. Build it once (`63baa77`).
- **Browser checks:** the version switch after a replace and the analytics opt-out were read too early. They now wait (`fddc79d`, `936cd05`).
- **Sign-in test:** `GET /api/public-config` is public by design and was missing from the allowlist (`9c7d66c`).

### Documents table rows drifted apart
- **What happened:** each added document made the rows' heights and borders misalign more.
- **Cause:** the Name cell was `display: flex`, so it stopped behaving as a table cell.
- **Fix:** the icon and link sit in an inner flex wrapper; the cell stays a table cell.
- **Commit:** `787df9d`

## 2026-12-11 · Milestone 1

### Trivy failed on 56 HIGH findings in the base image
- **What happened:** the `secrets-and-images` job failed at the Trivy scan. All 56 findings were Debian packages in `python:3.12-slim` (util-linux, openssl, perl-base and others); our Python packages had none.
- **Cause:** most had no distro patch yet, so nothing in our code could clear them.
- **Fix:** `apt-get upgrade` in the Dockerfile to take the patches that exist, and `ignore-unfixed: true` so the scan fails only on vulnerabilities that have a fix.
- **Commit:** `93a7d22`
- **Watch for:** unpatched OS vulnerabilities no longer block the build. Re-check the Trivy report occasionally.

### gitleaks failed with no leaks found
- **What happened:** the gitleaks step exited 1 although it reported "no leaks found".
- **Cause:** `gitleaks-action` scans `first-commit^..HEAD`. When the first commit is the root commit it has no parent, so git cannot resolve the range and the scan fails.
- **Fix:** run the gitleaks binary (Docker image, pinned version) over the full history instead of the action.
- **Commit:** `d0b4c9c`

### `npm audit` failed on vitest 2.x
- **What happened:** the `web` job failed with 6 vulnerabilities (2 critical, 1 high).
- **Cause:** vitest 2.x pulled in a vulnerable tinypool (prototype pollution leading to remote code execution) plus old vite and esbuild.
- **Fix:** upgraded vite to 8.4.2, vitest to 5.1.2, `@vitejs/plugin-react` to 6.3.1 and TypeScript to 5.9.3, all pinned exactly. Audit reports 0; lint, test and build pass.
- **Commit:** `1a17f5e`

### Every CI job failed at checkout: "couldn't find remote ref"
- **What happened:** all jobs on every run, including Dependabot's, died in `actions/checkout` before running any of our code.
- **Cause:** the repository had been created with Git's SHA-256 object format (64-character commit hashes). `actions/checkout` starts from a SHA-1 `git init` and cannot fetch SHA-256 refs. GitHub accepted the push, so nothing warned us.
- **Fix:** replayed the six commits, with the same messages and dates, into a SHA-1 repository. The GitHub repo had to be deleted and recreated because its format is fixed at creation. The old repo is kept locally in `../knowledge-retrieval-system-sha256-backup`.
- **Commit:** history rebuilt; the first commit is `587032b`.
- **Watch for:** `git rev-parse --show-object-format` must print `sha1` before pushing a new repo.

### `trivy-action@0.28.0` could not be resolved
- **What happened:** the image-scan job failed at "Set up job".
- **Cause:** the action's tags are now named `vX.Y.Z`; the version I pinned does not exist.
- **Fix:** pinned `aquasecurity/trivy-action@v0.36.0`.
- **Commit:** included in the CI workflow commit `807a4b2`.
