"""The sign-in rate limiter keeps bounded state however many clients it sees.

Its key is the client address, which callers influence (for example through X-Forwarded-For when
the proxy headers are trusted). Before this bound, every new address added an entry that was
never removed, so an unauthenticated caller could grow the API's memory without limit.
"""

from datetime import UTC, datetime, timedelta

from app.core.rate_limit import DEFAULT_MAX_TRACKED_KEYS, SlidingWindowRateLimiter

WINDOW = timedelta(minutes=1)
LIMIT = 3
MAX_TRACKED_CLIENTS = 5
SPOOFED_CLIENTS = 1_000
EXTRA_CLIENTS = 10
CLIENT = "203.0.113.10"


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 9, 17, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now += delta


def spoofed_address(number: int) -> str:
    return f"spoofed-client-{number}"


def test_tracks_at_most_the_configured_number_of_clients() -> None:
    limiter = SlidingWindowRateLimiter(
        LIMIT, WINDOW, FakeClock(), max_tracked_keys=MAX_TRACKED_CLIENTS
    )

    for number in range(SPOOFED_CLIENTS):
        limiter.allow(spoofed_address(number))

    assert limiter.tracked_key_count <= MAX_TRACKED_CLIENTS


def test_the_default_bound_applies_without_configuration() -> None:
    limiter = SlidingWindowRateLimiter(LIMIT, WINDOW, FakeClock())

    for number in range(DEFAULT_MAX_TRACKED_KEYS + EXTRA_CLIENTS):
        limiter.allow(spoofed_address(number))

    assert limiter.tracked_key_count == DEFAULT_MAX_TRACKED_KEYS


def test_clients_whose_window_passed_are_forgotten() -> None:
    clock = FakeClock()
    limiter = SlidingWindowRateLimiter(LIMIT, WINDOW, clock, max_tracked_keys=MAX_TRACKED_CLIENTS)
    for number in range(MAX_TRACKED_CLIENTS):
        limiter.allow(spoofed_address(number))

    clock.advance(WINDOW + timedelta(seconds=1))
    limiter.allow(CLIENT)

    assert limiter.tracked_key_count == 1


def test_a_client_at_its_limit_stays_blocked_while_others_come_and_go() -> None:
    limiter = SlidingWindowRateLimiter(
        LIMIT, WINDOW, FakeClock(), max_tracked_keys=MAX_TRACKED_CLIENTS
    )
    for _ in range(LIMIT):
        limiter.allow(CLIENT)

    for number in range(MAX_TRACKED_CLIENTS - 1):
        limiter.allow(spoofed_address(number))

    assert limiter.allow(CLIENT) is False
