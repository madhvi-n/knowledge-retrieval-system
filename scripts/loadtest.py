"""Load test for asking: a steady arrival rate of questions from many signed-in users.

    python scripts/loadtest.py --base http://localhost:5173 --admin-email you@example.com \
        --rate 4 --duration 900 --users 20

The spec's target is twice the expected first-year peak (about 4 answers a second) for 15 minutes with the 95th
percentile time to the first word under 2.5 seconds. Exit status is 1 when that, or an error rate under 1%, is
missed. The admin password is asked for at a prompt (or ADMIN_PASSWORD in the environment).

It creates throwaway reader accounts through the admin API (each question needs its own person because the app
limits each person to 20 questions a minute), asks questions that differ from each other so the answer cache is
never hit, and disables the accounts afterwards. Against the offline stand-in model it measures the app (search,
permissions, streaming, database), not a model vendor; run it against a staging stack with real models for those.
"""

import argparse
import asyncio
import getpass
import json
import os
import secrets
import statistics
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

TOPICS = ["annual leave", "expense reports", "remote work", "deployments", "procurement", "parental leave", "incidents"]


@dataclass
class Result:
    ok: bool
    ttft: float | None = None
    total: float = 0.0
    status: int = 0
    error: str = ""


@dataclass
class Session:
    email: str
    client: httpx.AsyncClient
    csrf: str = ""
    user_id: str = ""
    results: list[Result] = field(default_factory=list)


async def _retry(post: Callable[..., Awaitable[httpx.Response]], what: str, url: str, **kw: Any) -> httpx.Response:
    """The login limit is per address, so a script that signs in many people waits and tries again."""
    for _ in range(12):
        r = await post(url, **kw)
        if r.status_code != 429:
            return r
        await asyncio.sleep(10)
    raise SystemExit(f"{what}: kept being rate limited")


async def make_users(base: str, admin_email: str, admin_password: str, count: int) -> list[Session]:
    admin = httpx.AsyncClient(base_url=base, headers={"Origin": base}, timeout=30)
    r = await _retry(
        admin.post, "admin login", "/api/auth/login", json={"email": admin_email, "password": admin_password}
    )
    if r.status_code != 200:
        raise SystemExit(f"Admin sign-in failed ({r.status_code}).")
    admin.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    run = secrets.token_hex(3)
    sessions: list[Session] = []
    for n in range(count):
        email = f"loadtest-{run}-{n}@example.com"
        password = secrets.token_urlsafe(18) + " load test"
        invited = await admin.post(
            "/api/admin/users", json={"email": email, "name": f"Load test {n}", "role": "reader"}
        )
        invited.raise_for_status()
        token = invited.json()["setup_link"].split("token=")[-1]
        anonymous = httpx.AsyncClient(base_url=base, headers={"Origin": base}, timeout=30)
        s = await _retry(
            anonymous.post, "set password", "/api/auth/set-password", json={"token": token, "new_password": password}
        )
        if s.status_code != 204:
            raise SystemExit(f"Could not set a password ({s.status_code}): {s.text[:120]}")
        login = await _retry(anonymous.post, "login", "/api/auth/login", json={"email": email, "password": password})
        login.raise_for_status()
        anonymous.headers["X-CSRF-Token"] = login.json()["csrf_token"]
        sessions.append(Session(email, anonymous, login.json()["csrf_token"], invited.json()["user"]["id"]))
    sessions[0].client.__dict__["_admin"] = admin  # kept for cleanup
    return sessions


async def ask_once(session: Session, question: str) -> Result:
    started = time.perf_counter()
    ttft: float | None = None
    try:
        async with session.client.stream("POST", "/api/ask", json={"question": question}) as response:
            if response.status_code != 200:
                return Result(
                    False, None, time.perf_counter() - started, response.status_code, f"http {response.status_code}"
                )
            async for line in response.aiter_lines():
                if not line:
                    continue
                event = json.loads(line)
                if event["event"] == "delta" and ttft is None:
                    ttft = time.perf_counter() - started
                if event["event"] == "error":
                    return Result(False, ttft, time.perf_counter() - started, 200, event.get("code", "error"))
                if event["event"] == "done":
                    break
    except httpx.HTTPError as e:
        return Result(False, ttft, time.perf_counter() - started, 0, type(e).__name__)
    return Result(True, ttft, time.perf_counter() - started, 200)


def percentile(values: list[float], p: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(p / 100 * (len(ordered) - 1))))]


async def run(args: argparse.Namespace) -> int:
    password = os.environ.get("ADMIN_PASSWORD") or getpass.getpass("Admin password: ")
    print(f"creating {args.users} throwaway users ...", flush=True)
    sessions = await make_users(args.base, args.admin_email, password, args.users)
    admin: httpx.AsyncClient = sessions[0].client.__dict__["_admin"]
    all_results: list[Result] = []
    pending: set[asyncio.Task[Result]] = set()
    try:
        total = int(args.rate * args.duration)
        print(f"asking {total} questions at {args.rate}/s over {args.duration}s from {len(sessions)} users", flush=True)
        started = time.perf_counter()
        for i in range(total):
            due = started + i / args.rate
            await asyncio.sleep(max(0.0, due - time.perf_counter()))
            session = sessions[i % len(sessions)]
            question = f"What does the handbook say about {TOPICS[i % len(TOPICS)]}? (reference {secrets.token_hex(4)})"
            task = asyncio.create_task(ask_once(session, question))
            pending.add(task)
            task.add_done_callback(pending.discard)
            if i and i % int(max(1, args.rate * 30)) == 0:
                print(f"  {i}/{total} sent", flush=True)
        all_results = list(await asyncio.gather(*pending, return_exceptions=False)) if pending else []
        elapsed = time.perf_counter() - started
    finally:
        for s in sessions:  # leave nothing behind: disable the throwaway accounts
            try:
                await admin.patch(f"/api/admin/users/{s.user_id}", json={"disabled": True})
            except httpx.HTTPError:
                pass
            await s.client.aclose()
        await admin.aclose()
    return report(args, all_results, elapsed)


def report(args: argparse.Namespace, results: list[Result], elapsed: float) -> int:
    if not results:
        print("No questions finished.")
        return 1
    ok = [r for r in results if r.ok]
    ttft = [r.ttft for r in ok if r.ttft is not None]
    total = [r.total for r in ok]
    errors = len(results) - len(ok)
    by_error: dict[str, int] = {}
    for r in results:
        if not r.ok:
            by_error[r.error] = by_error.get(r.error, 0) + 1
    p95 = percentile(ttft, 95)
    rate = len(results) / elapsed
    print(f"\nquestions finished:   {len(results)} in {elapsed:.0f}s ({rate:.2f}/s achieved, {args.rate}/s asked)")
    print(f"errors:               {errors} ({100 * errors / len(results):.2f}%) {by_error or ''}")
    print(f"time to first word:   p50 {statistics.median(ttft):.3f}s  p95 {p95:.3f}s  p99 {percentile(ttft, 99):.3f}s")
    print(f"time to full answer:  p50 {statistics.median(total):.3f}s  p95 {percentile(total, 95):.3f}s")
    failed = []
    if not p95 <= args.p95_ttft:
        failed.append(f"p95 time to first word {p95:.3f}s is over {args.p95_ttft}s")
    if errors / len(results) > args.max_errors:
        failed.append(f"error rate {100 * errors / len(results):.2f}% is over {100 * args.max_errors:.0f}%")
    print("RESULT: " + ("PASS" if not failed else "FAIL: " + "; ".join(failed)))
    return 0 if not failed else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--base", required=True, help="the web address, for example http://localhost:5173")
    p.add_argument("--admin-email", required=True)
    p.add_argument("--rate", type=float, default=4.0, help="questions per second (default 4)")
    p.add_argument("--duration", type=int, default=900, help="seconds (default 900, 15 minutes)")
    p.add_argument("--users", type=int, default=20, help="throwaway users to spread the questions over")
    p.add_argument("--p95-ttft", type=float, default=2.5, help="seconds; fail above this")
    p.add_argument("--max-errors", type=float, default=0.01, help="fraction; fail above this")
    args = p.parse_args(argv)
    if args.users * 20 < args.rate * 60:
        p.error(
            f"{args.users} users can ask only {args.users * 20} questions a minute under the per-user limit; "
            f"{args.rate}/s needs at least {int(args.rate * 60 / 20) + 1}"
        )
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
