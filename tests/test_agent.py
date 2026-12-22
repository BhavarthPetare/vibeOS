"""Agent loop tests with a fake model (no server needed)."""
from vibeos import agent


def _call(name, args="{}"):
    return {"role": "assistant", "content": None,
            "tool_calls": [{"id": "1", "function": {"name": name, "arguments": args}}]}


def test_empty_reply_after_tool_result_is_nudged_once():
    replies = iter([_call("system_status"),
                    {"role": "assistant", "content": ""},          # silent stop
                    {"role": "assistant", "content": "All good."}])
    seen = []
    def fake(messages):
        seen.append(len(messages))
        return next(replies)
    out = agent.run("status?", chat_fn=fake, ask=lambda _: "n", out=lambda *_: None)
    assert out == "All good."
    assert len(seen) == 3


def test_empty_reply_is_not_nudged_forever():
    replies = iter([_call("system_status"),
                    {"role": "assistant", "content": ""},
                    {"role": "assistant", "content": ""}])
    out = agent.run("status?", chat_fn=lambda m: next(replies),
                    ask=lambda _: "n", out=lambda *_: None)
    assert out == ""


def test_unknown_tool_is_reported_not_crashed():
    replies = iter([_call("rm_everything"), {"role": "assistant", "content": "ok"}])
    out = agent.run("x", chat_fn=lambda m: next(replies), ask=lambda _: "n", out=lambda *_: None)
    assert out == "ok"
