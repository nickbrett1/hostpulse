"""Measure one host's CPU percentage over ssh.

One remote command covers both platforms: a Linux box answers with two
`/proc/stat` cpu lines a second apart, a Mac with the second `CPU usage` line
from `top -l 2` (the first line is the average since boot, not an interval).
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Sequence

SSH_OPTIONS = (
    "-o",
    "BatchMode=yes",
    "-o",
    "ConnectTimeout=5",
    "-o",
    "StrictHostKeyChecking=accept-new",
)

CPU_COMMAND = (
    "if [ -r /proc/stat ]; then "
    "head -1 /proc/stat; sleep 1; head -1 /proc/stat; "
    "else top -l 2 -n 0 -s 1 | grep -E '^CPU usage' | tail -1; fi"
)

Runner = Callable[[str, str], str]


def clamp(pct: float) -> int:
    """Whole percent, never outside 0-100."""
    return max(0, min(100, round(pct)))


def parse_proc_stat(line: str) -> tuple[int, int]:
    """(busy, total) jiffies from one `/proc/stat` cpu line."""
    fields = line.split()
    if not fields or fields[0] != "cpu" or len(fields) < 5:
        raise ValueError(f"not a /proc/stat cpu line: {line!r}")
    # user nice system idle iowait irq softirq steal. Guest time is already
    # counted inside user, so reading past steal would count it twice.
    values = [int(v) for v in fields[1:9]]
    idle = values[3] + values[4]
    return sum(values) - idle, sum(values)


def cpu_from_proc_stat(output: str) -> int:
    """Percent busy between the two `/proc/stat` samples."""
    lines = [ln for ln in output.splitlines() if ln.startswith("cpu ")]
    if len(lines) < 2:
        raise ValueError("expected two /proc/stat samples")
    busy_a, total_a = parse_proc_stat(lines[0])
    busy_b, total_b = parse_proc_stat(lines[-1])
    delta_total = total_b - total_a
    if delta_total <= 0:
        raise ValueError("no cpu time elapsed between samples")
    return clamp(100 * (busy_b - busy_a) / delta_total)


def cpu_from_top(output: str) -> int:
    """100 - idle from the last `CPU usage:` line of `top -l 2`."""
    lines = [ln for ln in output.splitlines() if ln.startswith("CPU usage:")]
    if not lines:
        raise ValueError("no CPU usage line in top output")
    for part in lines[-1].split(":", 1)[1].split(","):
        part = part.strip()
        if part.endswith("idle"):
            figure = part.removesuffix("idle").strip().removesuffix("%")
            return clamp(100 - float(figure))
    raise ValueError(f"no idle figure in {lines[-1]!r}")


def parse_cpu(output: str) -> int:
    """Dispatch on what the host answered: /proc/stat lines or a top line."""
    if any(ln.startswith("cpu ") for ln in output.splitlines()):
        return cpu_from_proc_stat(output)
    return cpu_from_top(output)


def split_port(address: str) -> tuple[str, list[str]]:
    """`host:port` -> (host, ["-p", port]); anything else is passed through.

    The NAS listens on 2222, not 22 - a port is the one thing an address can
    carry that plain `ssh user@host` cannot express. An IPv6 literal has colons
    of its own, so it counts as carrying a port only in the bracketed form that
    scp uses, `[fe80::1]:2222`.
    """
    host, sep, port = address.rpartition(":")
    if not sep or not host or not port.isdigit():
        return address, []
    if ":" in host:
        if host.startswith("[") and host.endswith("]"):
            return host[1:-1], ["-p", port]
        return address, []
    return host, ["-p", port]


def run_ssh(
    address: str, command: str, *, user: str = "nick", timeout: float = 20.0
) -> str:
    """Run one command on a host and return its stdout."""
    host, port_args = split_port(address)
    completed = subprocess.run(
        ["ssh", *SSH_OPTIONS, *port_args, f"{user}@{host}", command],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if completed.returncode != 0:
        stderr = completed.stderr.strip().splitlines()
        message = stderr[-1] if stderr else f"ssh exited {completed.returncode}"
        raise RuntimeError(message)
    return completed.stdout


LOCAL_ADDRESS = "local"


def run_local(_address: str, command: str, *, timeout: float = 20.0) -> str:
    """Run the command on this machine - the `local` address.

    A container shares the kernel's `/proc/stat`, so the numbers are the host's.
    Needed for a machine that will not accept its own ssh key (ryzen has no
    id_ed25519 in its own authorized_keys), so polling it would always fail.
    """
    completed = subprocess.run(
        ["sh", "-c", command],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if completed.returncode != 0:
        stderr = completed.stderr.strip().splitlines()
        message = stderr[-1] if stderr else f"sh exited {completed.returncode}"
        raise RuntimeError(message)
    return completed.stdout


def probe_host(addresses: Sequence[str], *, runner: Runner = run_ssh) -> int:
    """CPU percent from the first address that answers.

    Addresses are tried in order because MagicDNS answers with the tailnet
    address, and a host running `tailscale ssh` refuses port 22 there by
    policy - the LAN address is the way in. The special address `local` runs the
    command here instead of over ssh. When every address fails the error names
    each one, so a stale address reads as a stale address.
    """
    errors = []
    for address in addresses:
        run = run_local if address.strip().lower() == LOCAL_ADDRESS else runner
        try:
            return parse_cpu(run(address, CPU_COMMAND))
        except Exception as exc:  # noqa: BLE001 - any failure moves to the next address
            errors.append(f"{address}: {exc}")
    raise RuntimeError("; ".join(errors) or "no address configured")
