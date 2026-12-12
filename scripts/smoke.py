"""Wait until a deployed web address answers its health check, then check the pages that matter.

    python scripts/smoke.py https://retriv-staging-web.<domain> [--wait 300]

Exits 1 when the API behind the web app does not report healthy within the wait. Checks only what is public:
the health route, the home page, and that signing in is required for everything else.
"""

import argparse
import sys
import time
import urllib.error
import urllib.request


def fetch(url: str) -> tuple[int, bytes]:
    try:
        with urllib.request.urlopen(url, timeout=15) as response:  # noqa: S310 - the address is the pipeline's own
            return response.status, response.read()
    except urllib.error.HTTPError as e:
        return e.code, b""


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("base")
    p.add_argument("--wait", type=int, default=300)
    args = p.parse_args(argv)
    base = args.base.rstrip("/")
    deadline = time.monotonic() + args.wait
    while True:
        try:
            status, _ = fetch(f"{base}/api/health")
        except OSError:
            status = 0
        if status == 200:
            break
        if time.monotonic() > deadline:
            print(f"smoke: {base}/api/health did not answer 200 within {args.wait} s (last status {status})")
            return 1
        time.sleep(10)
    home, body = fetch(f"{base}/")
    if home != 200 or b'<div id="root">' not in body:
        print(f"smoke: the home page did not load (status {home})")
        return 1
    me, _ = fetch(f"{base}/api/me")
    if me != 401:
        print(f"smoke: /api/me answered {me} without a sign-in; expected 401")
        return 1
    print("smoke: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
