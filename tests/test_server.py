"""The HTTP surface: both paths answer, everything else 404s."""

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from hostpulse.__main__ import HEALTH_PATH, HOSTS_PATH, make_handler
from hostpulse.poller import Poller

LINUX_OUTPUT = "cpu  100 0 0 900 0 0 0 0 0 0\ncpu  200 0 0 1800 0 0 0 0 0 0\n"


def serve(poller):
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(poller))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    host, port = server.server_address[:2]
    return server, f"http://{host}:{port}"


def get(url):
    with urllib.request.urlopen(url, timeout=5) as response:
        return response.status, response.read()


def test_serves_health_and_hosts_json():
    poller = Poller({"hub": ["hub"]}, runner=lambda address, cmd: LINUX_OUTPUT)
    poller.poll_once()
    server, base = serve(poller)
    try:
        status, body = get(base + HEALTH_PATH)
        assert status == 200
        assert json.loads(body) == {"status": "ok"}

        status, body = get(base + HOSTS_PATH + "?x=1")
        assert status == 200
        snapshot = json.loads(body)
        assert snapshot["hosts"][0]["name"] == "hub"
        assert snapshot["hosts"][0]["cpu_pct"] == 10
    finally:
        server.shutdown()
        server.server_close()


def test_unknown_path_is_404():
    poller = Poller({}, runner=lambda address, cmd: LINUX_OUTPUT)
    server, base = serve(poller)
    try:
        try:
            get(base + "/nope")
        except urllib.error.HTTPError as err:
            assert err.code == 404
        else:
            raise AssertionError("expected a 404")
    finally:
        server.shutdown()
        server.server_close()
