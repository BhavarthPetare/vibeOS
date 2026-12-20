"""The agent loop: keep calling the model until it stops asking for tools.

Tool calls that only PROPOSE an action queue it; after each round the human
gate (run_pending) runs, and the outcomes go back to the model.
"""
import json

import httpx

from .tools import SCHEMAS, TOOLS
from .tools.actions import run_pending

URL = "http://localhost:8080/v1/chat/completions"
MAX_ROUNDS = 6
SYSTEM = ("You are the vibeOS assistant. Use tools to answer. Action tools only "
          "propose; a human confirms afterwards. Call one tool at a time if "
          "later steps depend on earlier results. Be brief.")


def chat(messages: list) -> dict:
    r = httpx.post(URL, json={"messages": messages, "tools": SCHEMAS,
                              "temperature": 0.2, "max_tokens": 512}, timeout=300)
    r.raise_for_status()
    return r.json()["choices"][0]["message"]


def run_tool(name: str, args: dict) -> dict:
    fn = TOOLS.get(name)
    if fn is None:
        return {"error": f"unknown tool {name}"}
    try:
        return fn(**args)
    except TypeError as e:           # model sent wrong/missing arguments
        return {"error": f"bad arguments: {e}"}


def run(question: str, chat_fn=chat, ask=input, out=print) -> str:
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": question}]
    for _ in range(MAX_ROUNDS):
        msg = chat_fn(messages)
        calls = msg.get("tool_calls")
        if not calls:
            return msg.get("content") or ""
        messages.append(msg)
        for call in calls:
            name = call["function"]["name"]
            try:
                args = json.loads(call["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            out(f"[tool call] {name}({args})")
            result = run_tool(name, args)
            out(f"[result]    {result}")
            messages.append({"role": "tool", "tool_call_id": call.get("id", name),
                             "content": json.dumps(result)})
        outcomes = run_pending(ask=ask, out=out)     # <- the human gate
        if outcomes:
            messages.append({"role": "user",
                             "content": f"Confirmation results: {json.dumps(outcomes)}"})
    return "[stopped: too many tool rounds]"
