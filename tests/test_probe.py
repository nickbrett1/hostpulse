"""CPU parsing and address fallback, without touching the network."""

import pytest

from hostpulse.probe import (
    clamp,
    cpu_from_proc_stat,
    cpu_from_top,
    parse_cpu,
    parse_proc_stat,
    probe_host,
    run_local,
)

# 100 jiffies of work out of 1000 elapsed -> 10%.
LINUX_OUTPUT = "cpu  100 0 0 900 0 0 0 0 0 0\ncpu  200 0 0 1800 0 0 0 0 0 0\n"

# top -l 2 prints two lines; only the last one is an interval.
MAC_OUTPUT = (
    "CPU usage: 4.10% user, 3.28% sys, 92.62% idle \n"
    "CPU usage: 14.69% user, 9.56% sys, 75.73% idle \n"
)


def test_clamp_keeps_percentages_in_range():
    assert clamp(-3) == 0
    assert clamp(0.4) == 0
    assert clamp(99.6) == 100
    assert clamp(140) == 100


def test_parse_proc_stat_splits_busy_and_total():
    # user nice system idle iowait irq softirq steal
    busy, total = parse_proc_stat("cpu  10 2 3 70 5 0 0 0 0 0")
    assert total == 90
    assert busy == total - (70 + 5)


def test_parse_proc_stat_rejects_other_lines():
    with pytest.raises(ValueError):
        parse_proc_stat("intr 1234")


def test_cpu_from_proc_stat_divides_the_deltas():
    assert cpu_from_proc_stat(LINUX_OUTPUT) == 10


def test_cpu_from_proc_stat_rejects_a_stalled_counter():
    stalled = "cpu  100 0 0 900 0 0 0 0 0 0\ncpu  100 0 0 900 0 0 0 0 0 0\n"
    with pytest.raises(ValueError):
        cpu_from_proc_stat(stalled)


def test_cpu_from_proc_stat_needs_both_samples():
    with pytest.raises(ValueError):
        cpu_from_proc_stat("cpu  1 0 0 9 0 0 0 0 0 0\n")


def test_cpu_from_top_uses_the_last_sample():
    assert cpu_from_top(MAC_OUTPUT) == 24


def test_cpu_from_top_rejects_output_without_a_usage_line():
    with pytest.raises(ValueError):
        cpu_from_top("load averages: 4.10 3.63 5.03\n")


def test_parse_cpu_picks_the_parser_from_the_output():
    assert parse_cpu(LINUX_OUTPUT) == 10
    assert parse_cpu(MAC_OUTPUT) == 24


def test_probe_host_falls_through_to_the_next_address():
    tried = []

    def runner(address, command):
        tried.append(address)
        if address == "tiny":  # MagicDNS answers with the tailnet address
            raise RuntimeError("tailnet policy does not permit you to SSH to this node")
        return LINUX_OUTPUT

    assert probe_host(["tiny", "192.168.1.78"], runner=runner) == 10
    assert tried == ["tiny", "192.168.1.78"]


def test_probe_host_reports_every_address_it_tried():
    def runner(address, command):
        raise RuntimeError(f"no route to {address}")

    try:
        probe_host(["tiny", "192.168.1.78"], runner=runner)
    except RuntimeError as err:
        message = str(err)
    else:
        raise AssertionError("expected every address to fail")
    assert "tiny" in message
    assert "192.168.1.78" in message


def test_local_address_never_uses_the_ssh_runner():
    def runner(address, command):
        raise AssertionError("the local address must not go over ssh")

    assert 0 <= probe_host(["local"], runner=runner) <= 100


def test_run_local_raises_with_the_last_error_line():
    try:
        run_local("local", "echo boom >&2; exit 3")
    except RuntimeError as err:
        assert "boom" in str(err)
    else:
        raise AssertionError("expected the failing command to raise")


def test_split_port_reads_a_trailing_port_only():
    from hostpulse.probe import split_port

    assert split_port("192.168.1.2:2222") == ("192.168.1.2", ["-p", "2222"])
    assert split_port("nas") == ("nas", [])
    assert split_port("192.168.1.69") == ("192.168.1.69", [])
    # An IPv6 literal has colons of its own and no port here.
    assert split_port("fe80::1") == ("fe80::1", [])
    assert split_port("[fe80::1]:2222") == ("fe80::1", ["-p", "2222"])
