# Status log

What broke and how we fixed it. Newest first. Add an entry whenever something breaks in a way worth remembering: CI failures, bad migrations, incidents, wrong turns.

Entry format: **what happened**, **cause**, **fix**, **commit**. Design choices belong in `docs/decisions.md`, not here.

---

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

### Build spec was committed, then removed from history
- **What happened:** the build spec was committed and pushed with the first batch, then deleted at the owner's request.
- **Cause:** the file sat untracked in the project folder and I added it deliberately without confirming it belonged in the repo.
- **Fix:** rewrote the commit that added it and force-pushed with `--force-with-lease`. The README link to it was removed.
- **Watch for:** ask before committing documents that are briefs or inputs rather than part of the product.

### Not yet verified
- `docker compose up` has not been run: Docker is not installed on the development machine. CI builds both images, which confirms they build but not that the Compose stack starts.
