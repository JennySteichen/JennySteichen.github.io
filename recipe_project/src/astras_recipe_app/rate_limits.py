"""
Request limits that protect the server and our costs from floods of requests.

Each category has a limit per client (per internet address) and a limit for everyone
together, counted in one-minute windows:

- `login`: starting a sign-in and Cognito's redirect back, together. Checked **before**
  anything is sent to Cognito, so a flood never reaches it.
- `invalid_session`: requests refused because the person isn't signed in (401).
- `forbidden`: requests refused for any other reason (403), such as a form posted from
  another site or a sign-in still waiting for approval.

A refused request gets a minimal 429 reply with Retry-After: no page, no database work.
Each client's first refusal in a minute is logged, not every one, so a flood can't fill
the log. The counts live in memory and reset every minute, and at most MAX_TRACKED_CLIENTS
clients are counted one by one in a minute, so memory stays bounded. (Clients beyond that
still count toward the overall limit.) This needs the app to run as a single process.

These limits don't cap bandwidth, and they don't cover requests sent straight to Cognito;
the plan's other layers do that.

The limits can be changed in config.yaml without editing code:

    rate_limits:
      login: {per_client: 30, overall: 1000}
"""

import ipaddress
import math
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

WINDOW_SECONDS = 60
MAX_TRACKED_CLIENTS = 10_000
LOOPBACK = frozenset({"127.0.0.1", "::1"})


@dataclass(frozen=True)
class Limit:
    """How many requests in one window: from one client, and from everyone together."""

    per_client: int
    overall: int


# Generous on purpose: they protect the server and our costs, not ration ordinary use.
DEFAULT_LIMITS = {
    "login": Limit(per_client=30, overall=1000),
    "invalid_session": Limit(per_client=30, overall=1000),
    "forbidden": Limit(per_client=30, overall=1000),
}


@dataclass(frozen=True)
class Decision:
    """Whether a request may go ahead; if not, when to try again and whether to log it."""

    allowed: bool
    retry_after: int = 0
    first_refusal: bool = False


def limits_from_config(section: Any) -> dict[str, Limit]:
    """DEFAULT_LIMITS, with any changes from config.yaml's `rate_limits` section applied.

    Raises:
        ValueError: The section names an unknown category or setting, or a limit isn't a
            whole number of at least 1.
    """
    limits = dict(DEFAULT_LIMITS)
    if not section:
        return limits
    if not isinstance(section, Mapping):
        raise ValueError("rate_limits must be a section of categories")
    for category, changes in section.items():
        if category not in limits:
            raise ValueError(f"rate_limits.{category} is not a known category")
        if not isinstance(changes, Mapping) or set(changes) - {"per_client", "overall"}:
            raise ValueError(f"rate_limits.{category} takes only per_client and overall")
        values = {"per_client": limits[category].per_client, "overall": limits[category].overall}
        for name, value in changes.items():
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"rate_limits.{category}.{name} must be a whole number above 0")
            values[name] = value
        limits[category] = Limit(**values)
    return limits


def client_address(peer: str, headers: Mapping[str, str], trusted_header: str | None) -> str:
    """The address a request came from.

    Behind Nginx and the Cloudflare Tunnel every request arrives from this machine, so the
    real address is in a header (CF-Connecting-IP), which Cloudflare sets and a client
    can't. That header is believed only when `trusted_header` names it and the request came
    from this machine; otherwise the connection's own address is used.
    """
    if trusted_header and peer in LOOPBACK:
        value = headers.get(trusted_header, "").strip()
        try:
            return str(ipaddress.ip_address(value))
        except ValueError:
            pass
    return peer or "unknown"


class RateLimiter:
    """Counts requests per category and client in one-minute windows. Safe across threads."""

    def __init__(
        self,
        limits: Mapping[str, Limit],
        clock: Callable[[], float] = time.monotonic,
        max_clients: int = MAX_TRACKED_CLIENTS,
    ) -> None:
        """Start with no counts. `clock` gives the time in seconds; tests pass their own."""
        self._limits = dict(limits)
        self._clock = clock
        self._max_clients = max_clients
        self._lock = threading.Lock()
        self._window = -1
        self._client_counts: dict[tuple[str, str], int] = {}
        self._overall_counts: dict[str, int] = {}
        self._logged: set[tuple[str, str]] = set()

    def _roll(self) -> int:
        """Start a fresh window if the minute changed; the seconds until the next one."""
        now = self._clock()
        window = math.floor(now / WINDOW_SECONDS)
        if window != self._window:
            self._window = window
            self._client_counts.clear()
            self._overall_counts.clear()
            self._logged.clear()
        return max(1, math.ceil((window + 1) * WINDOW_SECONDS - now))

    def _over(self, category: str, client: str) -> bool:
        limit = self._limits[category]
        return (
            self._client_counts.get((category, client), 0) >= limit.per_client
            or self._overall_counts.get(category, 0) >= limit.overall
        )

    def _count(self, category: str, client: str) -> None:
        key = (category, client)
        if key in self._client_counts or len(self._client_counts) < self._max_clients:
            self._client_counts[key] = self._client_counts.get(key, 0) + 1
        self._overall_counts[category] = self._overall_counts.get(category, 0) + 1

    def _refuse(self, category: str, client: str, retry_after: int) -> Decision:
        first = (category, client) not in self._logged
        if first and len(self._logged) < self._max_clients:
            self._logged.add((category, client))
        return Decision(allowed=False, retry_after=retry_after, first_refusal=first)

    def attempt(self, category: str, client: str) -> Decision:
        """Count a request that is about to be handled, unless a limit is already reached.

        A refused request is not counted, so a flood from one client can't use up the
        overall allowance that everyone else shares.
        """
        with self._lock:
            retry_after = self._roll()
            if self._over(category, client):
                return self._refuse(category, client, retry_after)
            self._count(category, client)
            return Decision(allowed=True)

    def record(self, category: str, client: str) -> None:
        """Count a request after it was handled, such as one that was refused with a 401."""
        with self._lock:
            self._roll()
            self._count(category, client)

    def check(self, category: str, client: str) -> Decision:
        """Whether a limit is reached in this category, without counting anything."""
        with self._lock:
            retry_after = self._roll()
            if self._over(category, client):
                return self._refuse(category, client, retry_after)
            return Decision(allowed=True)
