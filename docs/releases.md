# Releases

A release is a version tag, and a tag is how production gets deployed. Pushing `vX.Y.Z` runs
`.github/workflows/deploy.yml`, which checks the tag, builds and scans the API and web images, waits for you to
approve, deploys them to the VM, and only then creates a GitHub Release. Merging to `main` alone deploys nothing.

## Versions

[Semantic versioning](https://semver.org): `MAJOR.MINOR.PATCH`.

- **Patch** (`1.0.1`): bug fixes and documentation.
- **Minor** (`1.1.0`): new features that do not break anything that works today.
- **Major** (`2.0.0`): a change that needs action from whoever runs it (a setting renamed, a migration that cannot be
  undone).

The version lives in three places that must match the tag: `pyproject.toml`, `web/package.json` and the top of
`web/package-lock.json` (two lines). The workflow refuses to deploy when they differ. It is also passed into the API
image as `APP_VERSION`, which telemetry reports as `service.version`; a local build says `dev`.

## Cutting a release

1. On a branch, bump the version in `pyproject.toml`, `web/package.json` and `web/package-lock.json`.
2. Merge it to `main`.
3. Tag that commit and push the tag:

   ```bash
   git switch main && git pull
   git tag -a v1.0.1 -m "v1.0.1" && git push origin v1.0.1
   ```

4. Watch the **deploy** run in the Actions tab. If CI on `main` is still running it waits for it (up to 25 minutes).
5. When it reaches **Deploy to production**, open **Review deployments** and approve.
6. The release appears under Releases when the deploy has succeeded.

## Creating a release by hand

Actions > **release** > Run workflow (on `main`) creates the release for the newest `vX.Y.Z` tag, or for the tag you
type. Use it to show a tag under Releases before its deploy is approved, or to repair a missing release page.

- If the tag's **Deploy to production** job succeeded, it is a full release and becomes Latest.
- If not, it is a pre-release marked "not deployed yet", never Latest. When that tag's deploy succeeds, the deploy's
  publish job turns it into the full, latest release with the image digests.
- A full release that already exists is left as it is.

Rollback only accepts full releases, so a pre-release never counts as a version that ran in production.

## When it fails

| Failed at | What happened | What to do |
| --- | --- | --- |
| **verify** | The tag is not on `main`, the versions differ, or CI did not pass on that commit | Nothing was built. Fix it, delete the tag (`git push origin :refs/tags/v1.0.1 && git tag -d v1.0.1`) and tag again |
| **build** | A build or a critical, fixable vulnerability (Trivy) | Nothing was deployed. Fix it on `main`, bump the patch version, tag again |
| **deploy** | The VM could not be reached, or the new release did not become healthy | `retriv.sh` has already started the previous release again. If the cause was the VM, Actions > **deploy** > Run workflow with the tag as the ref; if it was the code, fix it, bump the patch version and tag again |
| **publish** | The deploy succeeded but the release page was not created | Re-run the failed job, or run the **release** workflow for the tag |

A version is never re-used for different code: once a tag has been deployed, a fix gets the next patch number.

## What a release produces

| What | Where |
| --- | --- |
| API image (also runs the worker) | `ghcr.io/<owner>/retriv-api:<version>`, `:<major>.<minor>` and `:sha-<commit>` |
| Web image | `ghcr.io/<owner>/retriv-web:<version>`, `:<major>.<minor>` and `:sha-<commit>` |
| On the VM | `~/<folder>/releases/<vX.Y.Z>/` (the Compose file, `retriv.sh` and the two image digests); the last five are kept |
| Release page | Generated notes (merged pull requests since the last tag), the run that deployed it and the image digests |
| Release assets | `retriv-vX.Y.Z-deploy.tgz` and `.sha256` (the Compose file and scripts the deploy copied to the VM, byte-for-byte reproducible from the commit), and `retriv-api-vX.Y.Z.sbom.cdx.json` / `retriv-web-vX.Y.Z.sbom.cdx.json` (CycloneDX SBOMs of the two images) |
| Build provenance | Signed by GitHub for both image digests (stored next to them in the registry) and for the deploy bundle. Check with `gh attestation verify oci://<image>@<digest> --repo <owner>/<repo>` or `gh attestation verify retriv-vX.Y.Z-deploy.tgz --repo <owner>/<repo>` |

The VM always runs the digest, never a tag. To go back to an earlier version, see Rollback in
[deployment.md](deployment.md). What is built and what is still open is in [milestones.md](milestones.md).
