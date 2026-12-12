import argparse
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
import loadtest  # noqa: E402
from loadtest import Result  # noqa: E402


def args(**kw: float) -> argparse.Namespace:
    return argparse.Namespace(**{"rate": 4.0, "p95_ttft": 2.5, "max_errors": 0.01, **kw})


def test_percentiles() -> None:
    values = [float(n) for n in range(1, 101)]
    assert loadtest.percentile(values, 50) == pytest.approx(50.0, abs=1)
    assert loadtest.percentile(values, 95) == pytest.approx(95.0, abs=1)
    assert loadtest.percentile([], 95) != loadtest.percentile([], 95)  # nan: nothing measured
    assert loadtest.percentile([7.0], 99) == 7.0


def good(ttft: float) -> Result:
    return Result(True, ttft, ttft + 0.5, 200)


def test_a_fast_clean_run_passes(capsys: pytest.CaptureFixture[str]) -> None:
    assert loadtest.report(args(), [good(0.2) for _ in range(100)], 25.0) == 0
    out = capsys.readouterr().out
    assert "RESULT: PASS" in out and "4.00/s achieved" in out


def test_a_slow_first_word_fails_the_run(capsys: pytest.CaptureFixture[str]) -> None:
    results = [good(0.2)] * 90 + [good(3.0)] * 10
    assert loadtest.report(args(), results, 25.0) == 1
    assert "p95 time to first word" in capsys.readouterr().out


def test_too_many_errors_fail_the_run_and_are_counted_by_kind(capsys: pytest.CaptureFixture[str]) -> None:
    results = [good(0.2)] * 95 + [Result(False, None, 1.0, 429, "http 429")] * 5
    assert loadtest.report(args(), results, 25.0) == 1
    out = capsys.readouterr().out
    assert "5.00%" in out and "http 429" in out


def test_nothing_finished_is_a_failure() -> None:
    assert loadtest.report(args(), [], 1.0) == 1


def test_too_few_users_for_the_rate_is_refused_up_front() -> None:
    with pytest.raises(SystemExit):
        loadtest.main(["--base", "http://x", "--admin-email", "a@b.c", "--rate", "4", "--users", "5"])
