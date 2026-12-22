"""Phase 4 tests: redaction, consent gate, cloud client. Fakes only: NO real request is ever sent."""
import json

import httpx
import pytest

from vibeos import agent, audit, cloud
from vibeos.redact import redact
from vibeos.tools import actions

FAKE_KEY = "nvapi-FAKEKEY1234567890abcdefXYZ"
PLANTED = (f"my key is {FAKE_KEY}, mail me at vibe.user+x@example.com, "
           "config in /home/vibeuser/vibeOS/.env")


# ---------- redaction ----------
@pytest.mark.parametrize("text,gone,cat", [
    ("key nvapi-abcDEF1234567890_xyz here", "nvapi-abcDEF", "api_key"),
    ("OPENAI sk-proj-AAAAbbbbCCCC1111dddd", "sk-proj-AAAA", "api_key"),
    ("gh token ghp_0123456789abcdefghijABCDEFGHIJ", "ghp_0123", "api_key"),
    ("aws AKIAIOSFODNN7EXAMPLE id", "AKIAIOSFODNN7EXAMPLE", "api_key"),
    ("aws_secret_access_key = wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "wJalrXUtn", "secret_value"),
    ("curl -H 'Authorization: Bearer abc.def.ghi123' x", "abc.def.ghi123", "auth_header"),
    ("Bearer Zm9vYmFyYmF6cXV4", "Zm9vYmFyYmF6cXV4", "auth_header"),
    ("password=hunter2 next", "hunter2", "secret_value"),
    ('{"db_password": "hunter2"}', "hunter2", "secret_value"),
    ("TOKEN: 'a b c'", "a b c", "secret_value"),
    ("client_secret=xyz&x=1", "xyz", "secret_value"),
    ("postgres://admin:s3cr3t@db.local/app", "s3cr3t", "password"),
    ("-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXk\n-----END OPENSSH PRIVATE KEY-----",
     "b3BlbnNzaC1rZXk", "private_key"),
    ("-----BEGIN RSA PRIVATE KEY-----\nMIIEtruncated", "MIIEtruncated", "private_key"),
    ("mail a.b+c@mail.example.co.uk now", "a.b+c@mail", "email"),
    ("sha 3f786850e387550fdab836ed7e6dc881de23001b done", "3f786850e3875", "token"),
    ("blob aGVsbG8gd29ybGQgSGVsbG8gV29ybGQgMTIzNDU2Nzg5MA== end", "aGVsbG8gd29y", "token"),
    ("file /home/vibeuser/notes.txt", "vibeuser", "home_path"),
    ("other /home/alice/x", "alice", "home_path"),
])
def test_redacts(text, gone, cat):
    out, cats = redact(text, home="/home/vibeuser")
    assert gone not in out, out
    assert cat in cats


def test_home_becomes_tilde():
    out, _ = redact("see /home/vibeuser/vibeOS/vibeos/tools/actions.py", home="/home/vibeuser")
    assert out == "see ~/vibeOS/vibeos/tools/actions.py"      # long path is NOT eaten as a token


@pytest.mark.parametrize("text", [
    "How do I configure zram swap priority on Ubuntu 26.04?",
    "Use /usr/lib/x86_64-linux-gnu/libc.so.6 and systemd-zram-generator",
    "a_very_long_snake_case_function_name_v2_with_more",
    "the word tokenizer is fine",
])
def test_normal_text_untouched(text):
    out, cats = redact(text, home="/home/vibeuser")
    assert out == text and cats == []


def test_multiple_and_idempotent():
    out, cats = redact(PLANTED, home="/home/vibeuser")
    assert FAKE_KEY not in out and "example.com" not in out and "vibeuser" not in out
    assert {"api_key", "email", "home_path"} <= set(cats)
    assert redact(out, home="/home/vibeuser")[0] == out


# ---------- fixtures ----------
@pytest.fixture
def env(tmp_path, monkeypatch):
    """Temp config/state dirs, a fake key, and a mock transport that records every request."""
    monkeypatch.setenv("VIBEOS_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("VIBEOS_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("NVIDIA_API_KEY", FAKE_KEY)
    monkeypatch.delenv("VIBEOS_CLOUD_MODEL", raising=False)
    sent, statuses = [], []

    def handler(req):
        sent.append(req)
        code = statuses.pop(0) if statuses else 200
        return httpx.Response(code, json={"choices": [{"message": {"content": "cloud says hi"}}]})

    real = httpx.Client
    monkeypatch.setattr(cloud.httpx, "Client", lambda **kw: real(
        **{**kw, "transport": httpx.MockTransport(handler)}))
    monkeypatch.setattr(cloud.time, "sleep", lambda s: None)
    actions.PENDING.clear()
    return sent, statuses


def _escalate(q="How should I plan swap?", s=PLANTED):
    return actions.escalate_to_cloud(q, s)


# ---------- consent gate ----------
def test_off_by_default_refuses(env):
    sent, _ = env
    r = _escalate()
    assert r["status"] == "refused" and "cloud is off" in r["reason"]
    assert actions.PENDING == [] and sent == []


def test_cli_toggle(env):
    assert cloud.enabled() is False
    cloud.set_enabled(True)
    assert cloud.enabled() is True
    assert json.loads((cloud.config_dir() / "config.json").read_text())["cloud_enabled"] is True
    cloud.set_enabled(False)
    assert cloud.enabled() is False


def test_enabled_only_queues_redacted(env):
    sent, _ = env
    cloud.set_enabled(True)
    r = _escalate()
    assert r["status"] == "needs_confirmation"
    assert sent == []                                     # nothing left the machine
    d = actions.describe(actions.PENDING[0])
    assert FAKE_KEY not in d["payload"] and "example.com" not in d["payload"]
    assert "/home/vibeuser" not in d["payload"] and "~/vibeOS/.env" in d["payload"]
    assert "nemotron-3.5-super" in d["summary"]


def test_long_text_truncated(env):
    cloud.set_enabled(True)
    _escalate("why? " * 2000, "x" * 9000)
    assert len(actions.PENDING[0].payload) <= cloud.MAX_CHARS


def test_decline_sends_nothing(env):
    sent, _ = env
    cloud.set_enabled(True)
    _escalate()
    res = actions.run_pending(ask=lambda _: "n", out=lambda *_: None)
    assert res[0]["ok"] is False and sent == []
    rec = json.loads(audit.log_path().read_text().splitlines()[-1])
    assert rec["approved"] is False


def test_confirm_sends_once_redacted_and_audits(env):
    sent, _ = env
    cloud.set_enabled(True)
    _escalate()
    shown = []
    res = actions.run_pending(ask=lambda _: "y", out=shown.append)
    assert res[0] == {"action": res[0]["action"], "ok": True, "detail": "cloud says hi"}
    assert len(sent) == 1
    body = sent[0].content.decode()
    assert FAKE_KEY not in body and "example.com" not in body and "/home/vibeuser" not in body
    assert sent[0].headers["authorization"] == f"Bearer {FAKE_KEY}"    # key only in the header
    assert any("text that will be sent" in s for s in shown)
    raw = audit.log_path().read_text()
    assert FAKE_KEY not in raw and "nvapi-" not in raw
    rec = json.loads(raw.splitlines()[-1])
    assert rec["approved"] is True and rec["cloud_model"] == cloud.model()
    assert "How should I plan swap?" in rec["payload"]


def test_turned_off_before_confirm_sends_nothing(env):
    sent, _ = env
    cloud.set_enabled(True)
    _escalate()
    cloud.set_enabled(False)
    res = actions.run_pending(ask=lambda _: "y", out=lambda *_: None)
    assert res[0]["ok"] is False and sent == []


def test_missing_key(env, monkeypatch):
    sent, _ = env
    monkeypatch.delenv("NVIDIA_API_KEY")
    with pytest.raises(cloud.CloudError, match="no key: create"):
        cloud.ask("hi")
    cloud.set_enabled(True)
    r = _escalate()
    assert r["status"] == "refused" and "no key" in r["reason"] and sent == []


def test_key_from_file(env, monkeypatch):
    monkeypatch.delenv("NVIDIA_API_KEY")
    cloud.config_dir().mkdir(parents=True)
    cloud.key_file().write_text("# comment\nexport NVIDIA_API_KEY='nvapi-fromfile123'\n")
    assert cloud.load_key() == "nvapi-fromfile123"


def test_429_retries_once(env):
    sent, statuses = env
    statuses += [429]
    assert cloud.ask("q") == "cloud says hi" and len(sent) == 2


def test_500_twice_gives_error_without_key(env):
    sent, statuses = env
    statuses += [503, 503]
    with pytest.raises(cloud.CloudError) as e:
        cloud.ask("q")
    assert len(sent) == 2 and FAKE_KEY not in str(e.value)


def test_400_not_retried(env):
    sent, statuses = env
    statuses += [400]
    with pytest.raises(cloud.CloudError):
        cloud.ask("q")
    assert len(sent) == 1


def test_agent_answer_goes_back_to_local_model(env):
    """Local model escalates -> human confirms -> cloud answer is handed back -> local model summarizes."""
    sent, _ = env
    cloud.set_enabled(True)
    replies = iter([
        {"role": "assistant", "content": None, "tool_calls": [{"id": "1", "function": {
            "name": "escalate_to_cloud",
            "arguments": json.dumps({"question": "Plan a backup strategy", "summary": PLANTED})}}]},
        {"role": "assistant", "content": "Summary of the cloud plan."}])
    seen = []
    out = agent.run("hard question", chat_fn=lambda m: seen.append(list(m)) or next(replies),
                    ask=lambda _: "y", out=lambda *_: None)
    assert out == "Summary of the cloud plan." and len(sent) == 1
    assert "cloud says hi" in seen[-1][-1]["content"]
