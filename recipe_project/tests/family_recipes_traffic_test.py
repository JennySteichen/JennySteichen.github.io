"""Tests for the server's traffic limits (deploy/family_recipes_traffic.py)."""

import ast
import importlib.util
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "deploy" / "family_recipes_traffic.py"
spec = importlib.util.spec_from_file_location("family_recipes_traffic", SCRIPT)
assert spec and spec.loader
traffic = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = traffic
spec.loader.exec_module(traffic)

NOON = datetime(2026, 12, 19, 12, 30, tzinfo=UTC)
GB = traffic.GB
USED = traffic.Usage("boot-1", 100, "2026-12-19T12", 50, "2026-12", 70)


class FakeSystem:
    """Records the commands, and plays a Tunnel that starts and stops."""

    def __init__(self, active=True, fail_on=None, qdisc=""):
        self.active, self.fail_on, self.qdisc = active, fail_on, qdisc
        self.commands = []

    def __call__(self, *command, check=True):
        self.commands.append(command)
        if self.fail_on and self.fail_on in command:
            raise subprocess.CalledProcessError(1, command)
        if "is-active" in command:
            return "active" if self.active else "inactive"
        if "stop" in command or "start" in command:
            self.active = "start" in command
        return self.qdisc if "show" in command else ""


def test_traffic_since_the_last_check_is_added_to_the_hour_and_the_month():
    usage = traffic.add_traffic(USED, "boot-1", 130, NOON)

    assert (usage.hour_bytes, usage.month_bytes, usage.counter) == (80, 100, 130)


def test_after_a_restart_everything_on_the_counter_is_new():
    usage = traffic.add_traffic(USED, "boot-2", 120, NOON)

    assert (usage.hour_bytes, usage.month_bytes) == (170, 190)


def test_a_counter_that_went_backwards_is_counted_from_zero():
    assert traffic.add_traffic(USED, "boot-1", 10, NOON).month_bytes == 80


def test_a_new_hour_starts_its_own_share_and_the_month_goes_on():
    usage = traffic.add_traffic(USED, "boot-1", 130, NOON.replace(hour=13))

    assert (usage.hour_bytes, usage.month_bytes) == (30, 100)


def test_a_new_month_starts_again():
    usage = traffic.add_traffic(USED, "boot-1", 130, datetime(2027, 1, 1, tzinfo=UTC))

    assert (usage.hour_bytes, usage.month_bytes) == (30, 30)


@pytest.mark.parametrize(
    ("hour_gb", "month_gb", "expected"),
    [(1.99, 1499, None), (2, 1499, "hour"), (0, 1500, "month"), (3, 1500, "month")],
)
def test_which_limit_is_used_up(hour_gb, month_gb, expected):
    usage = traffic.Usage(hour_bytes=int(hour_gb * GB), month_bytes=int(month_gb * GB))

    assert traffic.over_limit(usage, traffic.HOUR_GB, traffic.MONTH_GB) == expected


def test_the_limits_fit_the_allowance_even_if_every_hour_is_used_up():
    minute_gb = int(traffic.SPEED.removesuffix("Mbit")) * 60 / 8 / 1000

    assert 744 * (traffic.HOUR_GB + minute_gb) < 2048
    assert traffic.MONTH_GB + traffic.HOUR_GB + minute_gb < 2048


def test_the_tunnel_stops_at_a_limit_and_starts_again_after_it():
    system, saved = FakeSystem(), []

    paused = traffic.control_tunnel(USED, "hour", saved.append, system)
    assert paused.paused
    assert not system.active

    resumed = traffic.control_tunnel(paused, None, saved.append, system)
    assert not resumed.paused
    assert system.active
    assert saved[-1] == resumed


def test_a_tunnel_an_admin_stopped_stays_stopped():
    system = FakeSystem(active=False)

    usage = traffic.control_tunnel(USED, "hour", lambda _: None, system)
    traffic.control_tunnel(usage, None, lambda _: None, system)

    assert not system.active


def test_a_tunnel_started_by_hand_over_the_limit_is_stopped_again():
    system = FakeSystem(active=True)
    paused = traffic.replace(USED, paused=True)

    assert traffic.control_tunnel(paused, "month", lambda _: None, system).paused
    assert not system.active


@pytest.mark.parametrize(("reason", "command"), [("hour", "stop"), (None, "start")])
def test_a_failed_stop_or_start_is_saved_as_paused_so_it_is_tried_again(reason, command):
    saved = []
    with pytest.raises(subprocess.CalledProcessError):
        traffic.control_tunnel(
            traffic.replace(USED, paused=True), reason, saved.append, FakeSystem(fail_on=command)
        )

    assert saved[-1].paused


def test_the_totals_survive_being_saved(tmp_path):
    path = tmp_path / "state.json"
    assert traffic.load_usage(path) == traffic.Usage()

    traffic.save_usage(path, USED)

    assert traffic.load_usage(path) == USED
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


def test_a_damaged_state_file_is_an_error_not_a_fresh_start(tmp_path):
    path = tmp_path / "state.json"
    path.write_text("{", encoding="utf-8")

    with pytest.raises(ValueError):
        traffic.load_usage(path)


def test_the_speed_is_capped_once():
    system = FakeSystem(qdisc="qdisc mq 0: root")
    traffic.cap_speed("ens5", system)
    assert [c[2] for c in system.commands] == ["show", "replace", "replace"]
    assert "50Mbit" in system.commands[1]

    capped = FakeSystem(
        qdisc="qdisc tbf 1: root refcnt 2 rate 50Mbit burst 256Kb lat 400ms\n"
        "qdisc fq_codel 10: parent 1:1 limit 10240p"
    )
    traffic.cap_speed("ens5", capped)
    assert len(capped.commands) == 1


def test_the_interface_is_the_one_with_the_default_route():
    header = "Iface Destination Gateway Flags RefCnt Use Metric Mask MTU Window IRTT\n"
    local = "ens5 001A1FAC 00000000 0001 0 0 100 00F0FFFF 0 0 0\n"
    default = "ens5 00000000 01101AAC 0003 0 0 100 00000000 0 0 0\n"

    assert traffic.network_interface(header + local + default) == "ens5"
    with pytest.raises(RuntimeError):
        traffic.network_interface(header + local)


def test_status_shows_the_totals_and_changes_nothing(tmp_path, monkeypatch, capsys):
    path = tmp_path / "state.json"
    traffic.save_usage(path, traffic.Usage(hour_bytes=GB, month_bytes=3 * GB))
    monkeypatch.setattr(traffic, "STATE_FILE", path)
    before = path.read_bytes()

    assert traffic.main(["--status"]) == 0

    assert "this hour 1.000 of 2 GB, this month 3.000 of 1500 GB" in capsys.readouterr().out
    assert path.read_bytes() == before


def test_the_script_runs_on_the_servers_own_python():
    ast.parse(SCRIPT.read_text(encoding="utf-8"), feature_version=(3, 12))


def test_a_failed_check_takes_the_site_offline_and_the_check_runs_before_the_tunnel():
    service = SCRIPT.with_name("family-recipes-traffic.service").read_text(encoding="utf-8")

    assert "= success ] || systemctl --no-block stop cloudflared" in service
    assert "Before=cloudflared.service" in service
