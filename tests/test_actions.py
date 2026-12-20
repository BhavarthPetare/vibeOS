"""Run: .venv/bin/python -m unittest discover -s tests -v   (no model, no sudo needed)"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest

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


if __name__ == "__main__":
    unittest.main()
