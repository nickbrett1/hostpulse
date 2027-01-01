"""Poll every host on a timer and keep the newest answer in memory.

The HTTP handler never runs ssh: it answers from the last snapshot, so a host
that is slow or down delays only the next poll, never the request.
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from .probe import Runner, probe_host, run_ssh

DEFAULT_HOSTS = "ryzen,mac-studio,hub,tiny"
DEFAULT_INTERVAL = 30.0

# Where each box answers. MagicDNS hands out the tailnet address, and tiny's
# tailscale ssh refuses that address by policy, so the LAN address is what is
# tried (see probe.probe_host). mac-studio is the exception: it is the Mac, and
# the tailnet address is the route that has always worked.
FLEET_ADDRESSES = {
    "ryzen": "192.168.1.69",
    "hub": "192.168.1.81",
    "tiny": "192.168.1.78",
    "mac-studio": "100.77.144.14",
    # The NAS sshd is on 2222, not 22 - a host:port address (see split_port).
    "nas": "192.168.1.2:2222",
}


def parse_hosts(spec: str) -> dict[str, list[str]]:
    """`name=address,name` -> the address candidates to try for each host.

    A bare name is kept as a candidate too, so a host whose DNS record is right
    needs no configuration; the fleet address is only a fallback.
    """
    hosts: dict[str, list[str]] = {}
    for item in spec.split(","):
        item = item.strip()
        if not item:
            continue
        name, _, address = item.partition("=")
        name = name.strip()
        if not name:
            continue
        candidates = []
        if address.strip():
            candidates.append(address.strip())
        candidates.append(name)
        known = FLEET_ADDRESSES.get(name)
        if known and known not in candidates:
            candidates.append(known)
        hosts[name] = candidates
    return hosts


def now_iso() -> str:
    """UTC timestamp in the form the panel's consumers expect."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Poller:
    """Holds the newest snapshot and refreshes it on a background timer."""

    def __init__(
        self,
        hosts: dict[str, list[str]],
        *,
        interval: float = DEFAULT_INTERVAL,
        runner: Runner = run_ssh,
    ) -> None:
        self.hosts = hosts
        self.interval = max(1.0, interval)
        self.runner = runner
        self._lock = threading.Lock()
        self._snapshot = self._empty_snapshot()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _empty_snapshot(self) -> dict:
        """Every host known, none measured yet: `up: false` until the first
        poll answers, so a consumer cannot mistake "not polled" for 0% busy."""
        return {
            "generated_at": None,
            "hosts": [
                {"name": name, "cpu_pct": 0, "up": False, "error": "not polled yet"}
                for name in self.hosts
            ],
        }

    def snapshot(self) -> dict:
        """The last completed poll, without touching the network."""
        with self._lock:
            return {
                "generated_at": self._snapshot["generated_at"],
                "hosts": [dict(host) for host in self._snapshot["hosts"]],
            }

    def poll_once(self) -> dict:
        """Probe every host in parallel and store the result."""
        workers = max(1, len(self.hosts))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                name: pool.submit(probe_host, addresses, runner=self.runner)
                for name, addresses in self.hosts.items()
            }
            entries = []
            for name, future in futures.items():
                try:
                    entries.append(
                        {
                            "name": name,
                            "cpu_pct": future.result(),
                            "up": True,
                            "error": None,
                        }
                    )
                except Exception as exc:  # noqa: BLE001 - a dead host is an answer
                    entries.append(
                        {
                            "name": name,
                            "cpu_pct": 0,
                            "up": False,
                            "error": str(exc),
                        }
                    )
        snapshot = {"generated_at": now_iso(), "hosts": entries}
        with self._lock:
            self._snapshot = snapshot
        return self.snapshot()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.poll_once()
            except Exception:  # noqa: BLE001 - the loop must outlive one bad poll
                pass
            self._stop.wait(self.interval)

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run, name="hostpulse-poll", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def wait(self, seconds: float) -> bool:
        """Sleep until the next poll, waking early on stop()."""
        return self._stop.wait(seconds)


def parse_interval(value: str | None) -> float:
    """Poll interval in seconds, floored at 1 s so a typo cannot spin."""
    try:
        seconds = float(value if value is not None else DEFAULT_INTERVAL)
    except (TypeError, ValueError):
        return DEFAULT_INTERVAL
    return max(1.0, seconds)


__all__ = [
    "DEFAULT_HOSTS",
    "DEFAULT_INTERVAL",
    "FLEET_ADDRESSES",
    "Poller",
    "now_iso",
    "parse_hosts",
    "parse_interval",
]
