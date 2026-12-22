"""Daemon API tests: fake model, temp token/state dirs, nothing real runs except a throwaway listener."""
import json
import os
import stat
import tempfile
from unittest import mock

os.environ["VIBEOS_CONFIG_DIR"] = tempfile.mkdtemp()
os.environ.setdefault("VIBEOS_STATE_DIR", tempfile.mkdtemp())
os.environ["VIBEOS_PORT"] = "8765"

import pytest                                        # noqa: E402
from fastapi.testclient import TestClient            # noqa: E402

from vibeos import agent, audit, daemon              # noqa: E402
from vibeos.tools import actions                     # noqa: E402
from tests.test_actions import listener              # noqa: E402

GOOD = "http://127.0.0.1:8765"
AUTH = {"X-Vibeos-Token": daemon.TOKEN}


@pytest.fixture
def c():
    actions.PENDING.clear()
    return TestClient(daemon.app, base_url=GOOD)


def _queue_fake():
    """Queue a harmless plan without touching any real process."""
    return actions._queue(actions.Action("free_port", "fake plan", ["true"], "low"))["id"]


def test_token_file_is_private():
    p = daemon.token_path()
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    assert p.read_text().strip() == daemon.TOKEN
    assert daemon.load_token() == daemon.TOKEN       # created once, then reused


def test_missing_or_wrong_token_is_403(c):
    i = _queue_fake()
    assert c.post("/chat", json={"message": "hi"}).status_code == 403
    assert c.post(f"/confirm/{i}").status_code == 403
    assert c.post(f"/decline/{i}", headers={"X-Vibeos-Token": "nope"}).status_code == 403
    assert len(actions.PENDING) == 1                 # nothing was consumed


def test_bad_host_or_origin_is_403(c):
    assert c.get("/token", headers={"Host": "evil.example:8765"}).status_code == 403
    assert c.get("/token", headers={"Host": "127.0.0.1:9999"}).status_code == 403
    assert c.post("/confirm/1", headers={**AUTH, "Origin": "http://evil.example"}).status_code == 403
    r = c.get("/token")
    assert r.status_code == 200 and r.json()["token"] == daemon.TOKEN
    assert "access-control-allow-origin" not in r.headers


def test_confirm_unknown_id_is_404(c):
    assert c.post("/confirm/99999", headers=AUTH).status_code == 404
    assert c.post("/decline/99999", headers=AUTH).status_code == 404


def test_decline_runs_nothing(c):
    p, port = listener()
    try:
        assert actions.propose_free_port(port)["status"] == "needs_confirmation"
        i = c.get("/pending").json()[0]["id"]
        r = c.post(f"/decline/{i}", headers=AUTH)
        assert r.status_code == 200 and r.json()["ok"] is False
        assert p.poll() is None, "process must still be alive"
        assert c.get("/pending").json() == []
    finally:
        p.kill()
    last = json.loads(audit.log_path().read_text().splitlines()[-1])
    assert last["approved"] is False


def test_confirm_runs_exactly_once(c):
    i = _queue_fake()
    with mock.patch.object(actions, "_execute", return_value={"ok": True, "detail": "done"}) as ex:
        assert c.post(f"/confirm/{i}", headers=AUTH).json()["ok"] is True
        assert c.post(f"/confirm/{i}", headers=AUTH).status_code == 404
        assert c.post(f"/decline/{i}", headers=AUTH).status_code == 404
    assert ex.call_count == 1
    last = json.loads(audit.log_path().read_text().splitlines()[-1])
    assert last["approved"] is True


def test_chat_only_queues(c):
    """Fake model proposes an install; the daemon must queue it and run nothing."""
    replies = iter([
        {"role": "assistant", "content": None, "tool_calls": [{"id": "1", "function": {
            "name": "propose_install_package", "arguments": json.dumps({"package": "sl"})}}]},
        {"role": "assistant", "content": "Please approve the install."}])
    with mock.patch.object(agent, "chat", side_effect=lambda m: next(replies)), \
         mock.patch("subprocess.run") as run:
        r = c.post("/chat", json={"message": "install sl"}, headers=AUTH)
    run.assert_not_called()
    j = r.json()
    assert j["reply"] == "Please approve the install."
    assert j["pending"][0]["commands"] == ["sudo apt-get install -y sl"]
    assert j["pending"][0]["needs_sudo"] is True


def test_daemon_uses_sudo_n(c):
    """In the daemon, sudo must never wait for a password: it runs as `sudo -n`."""
    actions.propose_install_package("sl")
    i = c.get("/pending").json()[0]["id"]
    seen = []
    fail = mock.Mock(returncode=1, stdout="", stderr="sudo: a password is required")
    with mock.patch("subprocess.run", side_effect=lambda argv, **kw: seen.append(argv) or fail):
        r = c.post(f"/confirm/{i}", headers=AUTH).json()
    assert seen == [["sudo", "-n", "apt-get", "install", "-y", "sl"]]
    assert r["ok"] is False and "password" in r["detail"]


def test_status_and_page(c):
    s = c.get("/status").json()
    assert s["memory"]["ram_total_mb"] > 0 and "cpu_percent" in s["system"]
    assert "vibeOS" in c.get("/").text


def test_cloud_query_pending_and_confirm(c, monkeypatch, tmp_path):
    """Cloud query shows its redacted payload in /pending; nothing is sent until /confirm (fake cloud)."""
    from vibeos import cloud
    monkeypatch.setenv("VIBEOS_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-FAKEKEY1234567890abc")
    cloud.set_enabled(True)
    calls = []
    monkeypatch.setattr(cloud, "ask", lambda payload, model=None: calls.append(payload) or "answer")
    actions.escalate_to_cloud("hard q", "key nvapi-FAKEKEY1234567890abc in /home/vibeuser/x")
    p = c.get("/pending").json()[0]
    assert "nvapi-FAKE" not in p["payload"] and "~/x" in p["payload"] and calls == []
    r = c.post(f"/confirm/{p['id']}", headers=AUTH).json()
    assert r["ok"] is True and r["detail"] == "answer" and calls == [p["payload"]]
    assert c.post(f"/confirm/{p['id']}", headers=AUTH).status_code == 404
    assert len(calls) == 1
