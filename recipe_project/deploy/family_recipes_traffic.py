#!/usr/bin/python3
"""Keep the server inside its monthly transfer allowance, whatever the traffic is.

Installed as /usr/local/sbin/family-recipes-traffic and run every minute, as root, by
family-recipes-traffic.timer (see deploy/README.md). It counts every byte the server sends
and receives, and:

- over the hour's share: pauses the Cloudflare Tunnel until the next hour starts;
- over the month's limit: keeps the Tunnel off until the next month;
- always: caps how fast the server can send, so little can leave between two checks.

Only the Tunnel stops. The app keeps running and SSH keeps working. Hours and months are UTC.
It uses Ubuntu's own Python (3.12) and nothing else, so an app update can't break it.
"""

import argparse
import json
import subprocess
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

GB = 1_000_000_000
HOUR_GB = 2.0  # 1,500 GB spread over the 744 hours of a long month
MONTH_GB = 1500.0  # of the plan's 2,048
SPEED = "50Mbit"  # at most 0.375 GB a minute
STATE_FILE = Path("/var/lib/family-recipes-traffic/state.json")
TUNNEL = "cloudflared"

Run = Callable[..., str]


@dataclass(frozen=True)
class Usage:
    """The running totals, kept in the state file between checks."""

    boot_id: str = ""
    counter: int = 0
    hour: str = ""
    hour_bytes: int = 0
    month: str = ""
    month_bytes: int = 0
    paused: bool = False  # this program stopped the Tunnel, so it may start it again


def add_traffic(usage: Usage, boot_id: str, counter: int, now: datetime) -> Usage:
    """Add what passed since the last check, starting again at a new hour or month.

    The network counter restarts at zero when the server does, so after a restart
    everything on it is new.
    """
    restarted = boot_id != usage.boot_id or counter < usage.counter
    new = counter if restarted else counter - usage.counter
    hour, month = now.strftime("%Y-%m-%dT%H"), now.strftime("%Y-%m")
    return replace(
        usage,
        boot_id=boot_id,
        counter=counter,
        hour=hour,
        hour_bytes=new + (usage.hour_bytes if hour == usage.hour else 0),
        month=month,
        month_bytes=new + (usage.month_bytes if month == usage.month else 0),
    )


def over_limit(usage: Usage, hour_gb: float, month_gb: float) -> str | None:
    """Which limit is used up ("month" or "hour"), or None."""
    if usage.month_bytes >= month_gb * GB:
        return "month"
    if usage.hour_bytes >= hour_gb * GB:
        return "hour"
    return None


def load_usage(path: Path) -> Usage:
    """The saved totals, or empty ones on the first run. A damaged file is an error."""
    if not path.exists():
        return Usage()
    return Usage(**json.loads(path.read_text(encoding="utf-8")))


def save_usage(path: Path, usage: Usage) -> None:
    """Write the totals in one step, so a crash can't leave half a file."""
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(asdict(usage)), encoding="utf-8")
    temporary.replace(path)


def describe(usage: Usage, hour_gb: float, month_gb: float) -> str:
    """One line for the log and for --status."""
    return (
        f"this hour {usage.hour_bytes / GB:.3f} of {hour_gb:g} GB, "
        f"this month {usage.month_bytes / GB:.3f} of {month_gb:g} GB, "
        f"tunnel {'paused by the traffic limit' if usage.paused else 'not paused'}"
    )


def run_command(*command: str, check: bool = True) -> str:
    """Run a system command and return what it printed."""
    result = subprocess.run(command, check=check, capture_output=True, text=True, timeout=20)
    return result.stdout.strip()


def network_interface(route_table: str) -> str:
    """The interface that leads to the internet, from the text of /proc/net/route."""
    for line in route_table.splitlines()[1:]:
        fields = line.split()
        if fields[1] == "00000000" and fields[7] == "00000000":
            return fields[0]
    raise RuntimeError("No default network route")


def cap_speed(interface: str, run: Run = run_command) -> None:
    """Cap the sending speed, unless it is capped already. Connections share it fairly."""
    current = run("tc", "qdisc", "show", "dev", interface)
    if "qdisc tbf 1: root" in current and f"rate {SPEED}" in current and "fq_codel" in current:
        return
    change = ("tc", "qdisc", "replace", "dev", interface)
    run(*change, "root", "handle", "1:", "tbf", "rate", SPEED, "burst", "256kb", "latency", "400ms")
    run(*change, "parent", "1:1", "handle", "10:", "fq_codel")


def control_tunnel(
    usage: Usage, reason: str | None, save: Callable[[Usage], None], run: Run = run_command
) -> Usage:
    """Stop the Tunnel when a limit is used up; start it again only if this program stopped it.

    The state is saved before a stop and after a start, so whichever step fails, the next
    check tries again.
    """
    if reason:
        active = run("systemctl", "is-active", TUNNEL, check=False) in ("active", "activating")
        if active:
            usage = replace(usage, paused=True)
        save(usage)
        # --no-block: at start-up the Tunnel waits for this check, so don't wait for it.
        run("systemctl", "--no-block", "stop", TUNNEL)
        if active:
            print(f"Tunnel stopped: the {reason}'s traffic limit is used up.")
        return usage
    save(usage)
    if usage.paused:
        run("systemctl", "--no-block", "start", TUNNEL)
        usage = replace(usage, paused=False)
        save(usage)
        print("Tunnel started again: traffic is within its limits.")
    return usage


def read_counter(interface: str) -> int:
    """Bytes sent and received on the interface since the server started."""
    folder = Path("/sys/class/net") / interface / "statistics"
    return sum(int((folder / name).read_text()) for name in ("rx_bytes", "tx_bytes"))


def main(argv: list[str] | None = None) -> int:
    """Check the traffic once, or show the totals with --status."""
    parser = argparse.ArgumentParser(description="Keep the server inside its transfer allowance.")
    parser.add_argument("--status", action="store_true", help="show the totals; change nothing")
    parser.add_argument("--hour-gb", type=float, default=HOUR_GB, help="GB allowed in an hour")
    parser.add_argument("--month-gb", type=float, default=MONTH_GB, help="GB allowed in a month")
    args = parser.parse_args(argv)

    usage = load_usage(STATE_FILE)
    if not args.status:
        interface = network_interface(Path("/proc/net/route").read_text())
        cap_speed(interface)
        boot_id = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        usage = add_traffic(usage, boot_id, read_counter(interface), datetime.now(UTC))
        reason = over_limit(usage, args.hour_gb, args.month_gb)
        usage = control_tunnel(usage, reason, lambda state: save_usage(STATE_FILE, state))
    if args.status or usage.paused:
        print(describe(usage, args.hour_gb, args.month_gb))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
