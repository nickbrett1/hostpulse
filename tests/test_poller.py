"""Host spec parsing and the poller's cached snapshot."""

from hostpulse.poller import FLEET_ADDRESSES, Poller, parse_hosts, parse_interval

LINUX_OUTPUT = "cpu  100 0 0 900 0 0 0 0 0 0\ncpu  200 0 0 1800 0 0 0 0 0 0\n"


def test_parse_hosts_keeps_a_bare_name_and_its_fleet_address():
    hosts = parse_hosts("tiny, ryzen=192.168.1.69")
    assert list(hosts) == ["tiny", "ryzen"]
    assert hosts["tiny"] == ["tiny", FLEET_ADDRESSES["tiny"]]
    # An explicit address comes first and is not repeated as a fallback.
    assert hosts["ryzen"] == ["192.168.1.69", "ryzen"]
    assert parse_hosts("") == {}


def test_parse_interval_floors_at_one_second():
    assert parse_interval("45") == 45.0
    assert parse_interval("0") == 1.0
    assert parse_interval("nonsense") == 30.0
    assert parse_interval(None) == 30.0


def test_snapshot_before_the_first_poll_is_empty_not_zero():
    poller = Poller({"ryzen": ["192.168.1.69"]}, runner=lambda a, c: LINUX_OUTPUT)
    snap = poller.snapshot()
    assert snap["generated_at"] is None
    assert snap["hosts"] == [
        {"name": "ryzen", "cpu_pct": 0, "up": False, "error": "not polled yet"}
    ]


def test_poll_once_marks_a_dead_host_down_rather_than_stale():
    def runner(address, command):
        if address == "tiny":
            raise RuntimeError("ssh: connect timed out")
        return LINUX_OUTPUT

    poller = Poller(
        {"ryzen": ["ryzen"], "tiny": ["tiny"]},
        runner=runner,
    )
    snap = poller.poll_once()
    assert snap["generated_at"].endswith("Z")
    by_name = {host["name"]: host for host in snap["hosts"]}
    assert by_name["ryzen"] == {
        "name": "ryzen",
        "cpu_pct": 10,
        "up": True,
        "error": None,
    }
    assert by_name["tiny"]["cpu_pct"] == 0
    assert by_name["tiny"]["up"] is False
    assert "timed out" in by_name["tiny"]["error"]
    # And the served snapshot is the same answer, with no ssh in the request.
    assert poller.snapshot()["hosts"] == snap["hosts"]


def test_start_polls_and_stop_is_idempotent():
    calls = []

    def runner(address, command):
        calls.append(address)
        return LINUX_OUTPUT

    poller = Poller({"hub": ["hub"]}, interval=1.0, runner=runner)
    poller.start()
    for _ in range(50):
        if poller.snapshot()["generated_at"]:
            break
        poller.wait(0.05)
    poller.stop()
    poller.stop()
    assert calls == ["hub"]
    assert poller.snapshot()["hosts"][0]["up"] is True


def test_the_nas_fleet_address_carries_its_ssh_port():
    # The NAS sshd listens on 2222; a bare `nas` name only works where ssh
    # config knows that, so the fallback address spells the port out.
    hosts = parse_hosts("nas")
    assert hosts["nas"] == ["nas", "192.168.1.2:2222"]
