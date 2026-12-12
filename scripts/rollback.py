"""Move an environment back to the previous Container Apps revision.

    python scripts/rollback.py <resource-group> <name-prefix>      e.g. retriv-staging-rg retriv-staging

The API and web apps get their traffic shifted to the previous revision (instant, nothing is redeployed). The
worker has no traffic, so its previous revision is activated and the current one switched off. Prints what it
did; exits 1 and changes nothing when there is no earlier revision to go back to.
"""

import json
import subprocess
import sys
from typing import Any

WITH_TRAFFIC = ("api", "web")
WORKER = "worker"


def az(*args: str) -> Any:
    out = subprocess.run(["az", *args, "--output", "json"], check=True, capture_output=True, text=True).stdout
    return json.loads(out) if out.strip() else None


def previous_revision(revisions: list[dict[str, Any]], current: str) -> str | None:
    """The newest active revision created before `current`. Revisions come from `az containerapp revision list`."""
    by_age = sorted(revisions, key=lambda r: r["properties"]["createdTime"])
    names = [r["name"] for r in by_age]
    if current not in names:
        return None
    older = [r["name"] for r in by_age[: names.index(current)] if r["properties"].get("active")]
    return older[-1] if older else None


def current_revision(revisions: list[dict[str, Any]]) -> str:
    """The revision taking the most traffic; for an app without traffic rules, the newest active one."""
    weighted = [r for r in revisions if r["properties"].get("trafficWeight", 0) > 0]
    pool = weighted or [r for r in revisions if r["properties"].get("active")]
    newest = max(pool, key=lambda r: (r["properties"].get("trafficWeight", 0), r["properties"]["createdTime"]))
    return str(newest["name"])


def plan(group: str, prefix: str) -> list[list[str]]:
    """The `az` commands to run, or raise SystemExit when any app has nothing to go back to."""
    commands: list[list[str]] = []
    for app in (*WITH_TRAFFIC, WORKER):
        name = f"{prefix}-{app}"
        revisions = az("containerapp", "revision", "list", "-n", name, "-g", group)
        current = current_revision(revisions)
        previous = previous_revision(revisions, current)
        if previous is None:
            raise SystemExit(f"{name}: there is no earlier active revision than {current}; nothing was changed.")
        print(f"{name}: {current} -> {previous}")
        if app in WITH_TRAFFIC:
            commands.append(
                [
                    "containerapp",
                    "ingress",
                    "traffic",
                    "set",
                    "-n",
                    name,
                    "-g",
                    group,
                    "--revision-weight",
                    f"{previous}=100",
                ]
            )
        else:
            commands.append(["containerapp", "revision", "activate", "-n", name, "-g", group, "--revision", previous])
            commands.append(["containerapp", "revision", "deactivate", "-n", name, "-g", group, "--revision", current])
    return commands


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    group, prefix = argv
    for command in plan(group, prefix):  # planned in full first, so a missing revision changes nothing
        az(*command)
    print("rolled back")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
