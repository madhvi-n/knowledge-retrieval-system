# Deployment runbook

## When we deploy

Production deployments run on Tuesdays and Thursdays at 14:00 UTC. There is a change freeze from the fifteenth of December until the third of January; only emergency fixes approved by the VP of Engineering are deployed during the freeze.

## How a release goes out

Every change to production needs approval from two reviewers, at least one of whom is on the owning team. The pipeline first deploys to a canary that receives ten percent of traffic for thirty minutes. If the error rate stays below one percent, the release continues to all regions.

## Rolling back

To roll back, run `releasectl rollback --previous` from the release channel. The previous container revision is restored within about five minutes. Always post the rollback in the release channel and open an incident if customers were affected.

## Database migrations

Migrations must be backward compatible with the previous release. Destructive changes, such as dropping a column, are split into two releases, at least one week apart.
