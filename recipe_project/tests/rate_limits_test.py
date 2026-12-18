"""Tests for the request limits (rate_limits.py). A fake clock stands in for the real one."""

import pytest

from astras_recipe_app import rate_limits
from astras_recipe_app.rate_limits import Limit, RateLimiter


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock(1_000_040.0)  # 20 seconds into a minute


def limiter(clock, per_client=3, overall=5, max_clients=100):
    return RateLimiter({"login": Limit(per_client, overall)}, clock, max_clients)


def test_a_client_may_make_up_to_its_limit_in_a_minute(clock):
    limits = limiter(clock)

    results = [limits.attempt("login", "1.1.1.1").allowed for _ in range(4)]

    assert results == [True, True, True, False]


def test_a_refusal_says_when_the_next_minute_starts(clock):
    limits = limiter(clock)
    for _ in range(3):
        limits.attempt("login", "1.1.1.1")

    decision = limits.attempt("login", "1.1.1.1")

    assert decision.retry_after == 40


def test_the_limit_resets_in_the_next_minute(clock):
    limits = limiter(clock)
    for _ in range(4):
        limits.attempt("login", "1.1.1.1")

    clock.now += 40

    assert limits.attempt("login", "1.1.1.1").allowed


def test_each_client_has_its_own_allowance(clock):
    limits = limiter(clock)
    for _ in range(3):
        limits.attempt("login", "1.1.1.1")

    assert not limits.attempt("login", "1.1.1.1").allowed
    assert limits.attempt("login", "2.2.2.2").allowed


def test_the_overall_limit_covers_everyone_together(clock):
    limits = limiter(clock, per_client=3, overall=5)
    for client in ("1.1.1.1", "1.1.1.1", "2.2.2.2", "2.2.2.2", "3.3.3.3"):
        assert limits.attempt("login", client).allowed

    assert not limits.attempt("login", "4.4.4.4").allowed


def test_refused_requests_do_not_use_up_everyone_elses_allowance(clock):
    limits = limiter(clock, per_client=2, overall=5)
    for _ in range(50):
        limits.attempt("login", "1.1.1.1")  # a flood from one client: 2 allowed, 48 refused

    allowed = [limits.attempt("login", f"2.2.2.{n}").allowed for n in range(3)]

    assert allowed == [True, True, True]


def test_only_the_first_refusal_in_a_minute_is_marked_for_the_log(clock):
    limits = limiter(clock, per_client=1)
    limits.attempt("login", "1.1.1.1")

    refusals = [limits.attempt("login", "1.1.1.1") for _ in range(3)]

    assert [r.first_refusal for r in refusals] == [True, False, False]
    clock.now += 60
    limits.attempt("login", "1.1.1.1")
    assert limits.attempt("login", "1.1.1.1").first_refusal


def test_recorded_failures_count_toward_the_limit_and_check_counts_nothing(clock):
    limits = RateLimiter({"forbidden": Limit(2, 100)}, clock)

    assert limits.check("forbidden", "1.1.1.1").allowed
    limits.record("forbidden", "1.1.1.1")
    assert limits.check("forbidden", "1.1.1.1").allowed
    limits.record("forbidden", "1.1.1.1")

    assert not limits.check("forbidden", "1.1.1.1").allowed
    assert limits.check("forbidden", "2.2.2.2").allowed


def test_memory_stays_bounded_when_many_clients_appear(clock):
    limits = limiter(clock, per_client=1, overall=1_000, max_clients=10)
    for n in range(500):
        limits.attempt("login", f"10.0.{n // 256}.{n % 256}")
        limits.attempt("login", f"10.0.{n // 256}.{n % 256}")  # each one's refusal is noted

    assert len(limits._client_counts) <= 10
    assert len(limits._logged) <= 10


def test_clients_beyond_the_tracked_number_still_count_overall(clock):
    limits = limiter(clock, per_client=100, overall=5, max_clients=1)
    for n in range(5):
        assert limits.attempt("login", f"10.0.0.{n}").allowed

    assert not limits.attempt("login", "10.0.0.99").allowed


# -------------------------
# Settings from config.yaml
# -------------------------


def test_without_a_section_the_defaults_apply():
    assert rate_limits.limits_from_config(None) == rate_limits.DEFAULT_LIMITS


def test_config_changes_only_what_it_names():
    limits = rate_limits.limits_from_config({"login": {"per_client": 10}})

    assert limits["login"] == Limit(per_client=10, overall=1000)
    assert limits["forbidden"] == rate_limits.DEFAULT_LIMITS["forbidden"]


@pytest.mark.parametrize(
    "section, message",
    [
        (["login"], "section of categories"),
        ({"logins": {"overall": 5}}, "not a known category"),
        ({"login": {"burst": 5}}, "only per_client and overall"),
        ({"login": 5}, "only per_client and overall"),
        ({"login": {"overall": 0}}, "above 0"),
        ({"login": {"overall": "5"}}, "above 0"),
        ({"login": {"overall": True}}, "above 0"),
    ],
)
def test_bad_limit_settings_are_refused(section, message):
    with pytest.raises(ValueError, match=message):
        rate_limits.limits_from_config(section)


# -------------------------
# Whose address a request is counted under
# -------------------------


HEADER = "CF-Connecting-IP"


def test_behind_the_proxy_the_visitors_own_address_is_used():
    assert rate_limits.client_address("127.0.0.1", {HEADER: "203.0.113.5"}, HEADER) == (
        "203.0.113.5"
    )
    assert rate_limits.client_address("::1", {HEADER: "2001:db8::1"}, HEADER) == "2001:db8::1"


def test_the_header_is_ignored_unless_the_request_came_from_this_machine():
    assert rate_limits.client_address("198.51.100.7", {HEADER: "203.0.113.5"}, HEADER) == (
        "198.51.100.7"
    )


def test_the_header_is_ignored_when_no_header_is_trusted():
    assert rate_limits.client_address("127.0.0.1", {HEADER: "203.0.113.5"}, None) == "127.0.0.1"


@pytest.mark.parametrize("value", ["", "not-an-address", "203.0.113.5, 10.0.0.1"])
def test_a_header_that_is_not_one_address_is_ignored(value):
    assert rate_limits.client_address("127.0.0.1", {HEADER: value}, HEADER) == "127.0.0.1"


def test_a_request_with_no_address_is_counted_together():
    assert rate_limits.client_address("", {}, None) == "unknown"
