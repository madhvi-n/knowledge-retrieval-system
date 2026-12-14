import fakeredis

from api.ratelimit import MemoryRateLimiter, RedisRateLimiter


class Time:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def exercise(limiter, clock: Time) -> None:  # type: ignore[no-untyped-def]
    assert [limiter.allow("login", "1.1.1.1", 3, 60) for _ in range(5)] == [True, True, True, False, False]
    assert limiter.allow("login", "2.2.2.2", 3, 60) is True  # another address has its own count
    assert limiter.allow("other", "1.1.1.1", 3, 60) is True  # and another limit its own
    clock.t += 61
    assert limiter.allow("login", "1.1.1.1", 3, 60) is True  # a new window starts fresh


def test_memory_limiter() -> None:
    clock = Time()
    exercise(MemoryRateLimiter(clock), clock)


def test_redis_limiter() -> None:
    clock = Time()
    exercise(RedisRateLimiter(fakeredis.FakeRedis(), clock), clock)


def test_redis_limiter_keeps_limiting_in_process_when_redis_is_down() -> None:
    class Down:
        def pipeline(self):  # type: ignore[no-untyped-def]
            raise ConnectionError("redis is down")

    limiter = RedisRateLimiter(Down())
    assert [limiter.allow("ask", "u1", 3, 60) for _ in range(5)] == [True, True, True, False, False]
    assert limiter.allow("ask", "u2", 3, 60) is True  # still per key
