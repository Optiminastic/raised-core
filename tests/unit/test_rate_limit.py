from datetime import UTC, datetime, timedelta

from app.core.rate_limit import SlidingWindowRateLimiter

WINDOW = timedelta(minutes=1)
LIMIT = 3
CLIENT = "203.0.113.10"
OTHER_CLIENT = "203.0.113.20"


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 9, 17, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now += delta


def test_allows_requests_up_to_the_limit_then_blocks() -> None:
    limiter = SlidingWindowRateLimiter(LIMIT, WINDOW, FakeClock())

    results = [limiter.allow(CLIENT) for _ in range(LIMIT + 1)]

    assert results == [True, True, True, False]


def test_allows_again_after_the_window_passes() -> None:
    clock = FakeClock()
    limiter = SlidingWindowRateLimiter(LIMIT, WINDOW, clock)
    for _ in range(LIMIT):
        limiter.allow(CLIENT)

    clock.advance(WINDOW + timedelta(seconds=1))

    assert limiter.allow(CLIENT) is True


def test_limits_each_key_independently() -> None:
    limiter = SlidingWindowRateLimiter(LIMIT, WINDOW, FakeClock())
    for _ in range(LIMIT):
        limiter.allow(CLIENT)

    assert limiter.allow(OTHER_CLIENT) is True
