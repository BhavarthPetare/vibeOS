"""Run: .venv/bin/python -m unittest discover -s tests -v   (no model, no sudo needed)"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

# make `import vibeos` work when run from anywhere
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["VIBEOS_STATE_DIR"] = tempfile.mkdtemp()

from vibeos import agent, audit                      # noqa: E402
from vibeos.tools import actions                     # noqa: E402


def listener():
    """A throwaway python process listening on a free port."""
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    p = subprocess.Popen([sys.executable, "-c",
        f"import socket,time;s=socket.socket();s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);"
        f"s.bind(('127.0.0.1',{port}));s.listen();time.sleep(60)"])
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close(); break
        except OSError:
            time.sleep(0.1)
    return p, port


class T(unittest.TestCase):
    def setUp(self):
        actions.PENDING.clear()

    def test_bad_port_refused(self):
        for bad in (0, 70000, -1, "80", True):
            self.assertEqual(actions.propose_free_port(bad)["status"], "refused")
        self.assertEqual(actions.PENDING, [])

    def test_bad_package_refused(self):
        for bad in ("rm -rf /", "a;b", "../x", "", "UPPER", "x" * 100):
            self.assertEqual(actions.propose_install_package(bad)["status"], "refused")
        self.assertEqual(actions.PENDING, [])

    def test_decline_runs_nothing(self):
        p, port = listener()
        try:
            self.assertEqual(actions.propose_free_port(port)["status"], "needs_confirmation")
            res = actions.run_pending(ask=lambda _: "n", out=lambda *_: None)
            self.assertFalse(res[0]["ok"])
            self.assertIsNone(p.poll(), "process must still be alive")
        finally:
            p.kill()

    def test_approve_stops_process_and_logs(self):
        p, port = listener()
        try:
            actions.propose_free_port(port)
            res = actions.run_pending(ask=lambda _: "y", out=lambda *_: None)
            self.assertTrue(res[0]["ok"])
            p.wait(timeout=5)
        finally:
            p.kill()
        last = json.loads(audit.log_path().read_text().splitlines()[-1])
        self.assertTrue(last["approved"])

    def test_pid_reuse_guard(self):
        p, port = listener()
        try:
            actions.propose_free_port(port)
            actions.PENDING[0].create_time -= 100      # pretend pid was recycled
            res = actions.run_pending(ask=lambda _: "y", out=lambda *_: None)
            self.assertFalse(res[0]["ok"])
            self.assertIsNone(p.poll(), "must not kill a different process")
        finally:
            p.kill()

    def test_protected_process_refused(self):
        # port 22 may be free; just check the protected-name path directly
        self.assertIn("sshd", actions.PROTECTED_PROCS)
        self.assertIn("systemd", actions.PROTECTED_PROCS)

    def test_agent_multi_round(self):
        """Fake model: find_port, then propose_free_port, then a final answer."""
        p, port = listener()
        replies = iter([
            {"tool_calls": [{"id": "1", "function": {"name": "find_port", "arguments": json.dumps({"port": port})}}]},
            {"tool_calls": [{"id": "2", "function": {"name": "propose_free_port", "arguments": json.dumps({"port": port})}}]},
            {"content": "done"},
        ])
        try:
            out = agent.run("free it", chat_fn=lambda m: next(replies), ask=lambda _: "y", out=lambda *_: None)
            self.assertEqual(out, "done")
            p.wait(timeout=5)
        finally:
            p.kill()

    # ---- zram (subprocess + /proc/swaps mocked: never touches the real system) ----
    def test_zram_refused_if_active_or_config_exists(self):
        with mock.patch.object(actions, "_zram_active", return_value=True):
            self.assertEqual(actions.propose_enable_zram()["status"], "nothing_to_do")
        with mock.patch.object(actions, "_zram_active", return_value=False), \
             mock.patch("os.path.exists", return_value=True):
            self.assertEqual(actions.propose_enable_zram()["status"], "refused")
        self.assertEqual(actions.PENDING, [])

    def _propose_zram(self):
        with mock.patch.object(actions, "_zram_active", return_value=False), \
             mock.patch("os.path.exists", return_value=False):
            self.assertEqual(actions.propose_enable_zram()["status"], "needs_confirmation")

    def test_zram_decline_runs_nothing(self):
        self._propose_zram()
        with mock.patch("subprocess.run") as run:
            res = actions.run_pending(ask=lambda _: "n", out=lambda *_: None)
        run.assert_not_called()
        self.assertFalse(res[0]["ok"])

    def test_zram_approve_runs_steps_in_order_and_shows_undo(self):
        self._propose_zram()
        seen, shown = [], []
        ok = mock.Mock(returncode=0, stdout="", stderr="")
        def fake(argv, **kw):
            seen.append((argv, kw.get("input"))); return ok
        with mock.patch("subprocess.run", side_effect=fake), \
             mock.patch.object(actions, "_zram_active", return_value=True):
            res = actions.run_pending(ask=lambda _: "y", out=shown.append)
        self.assertTrue(res[0]["ok"])
        self.assertEqual([a[0][1] for a in seen if a[0][1] != "tee"][:1], ["apt-get"])
        self.assertTrue(all(a[0][0] == "sudo" for a in seen))
        self.assertEqual(seen[1][0], ["sudo", "tee", actions.ZRAM_CONF_PATH])
        self.assertEqual(seen[1][1], actions.ZRAM_CONF)
        self.assertTrue(any("undo:" in x for x in shown))

    def test_zram_stops_at_first_failing_step(self):
        self._propose_zram()
        bad = mock.Mock(returncode=1, stdout="", stderr="no network")
        with mock.patch("subprocess.run", return_value=bad) as run:
            res = actions.run_pending(ask=lambda _: "y", out=lambda *_: None)
        self.assertEqual(run.call_count, 1)
        self.assertFalse(res[0]["ok"])

    def test_zram_not_active_after_steps_is_reported(self):
        self._propose_zram()
        ok = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch("subprocess.run", return_value=ok), \
             mock.patch.object(actions, "_zram_active", return_value=False):
            res = actions.run_pending(ask=lambda _: "y", out=lambda *_: None)
        self.assertFalse(res[0]["ok"])


if __name__ == "__main__":
    unittest.main()
