"""Read-only diagnostic using SmartAgent's actual model API contract."""
from __future__ import annotations

import argparse
import json
import tempfile
import threading
from pathlib import Path

from agent_core import LocalAgent
from paths import APP_DATA

HOST = "http://127.0.0.1:11434"
MODEL = "qwen3.5:9b-q4_K_M"
LOCAL_HOSTS = {HOST, "http://localhost:11434"}
PING_TOOLS = [{
    "type": "function",
    "function": {
        "name": "ping_tool",
        "description": "A harmless diagnostic tool; this call will not be executed.",
        "parameters": {
            "type": "object",
            "properties": {"value": {"type": "string"}},
            "required": ["value"],
            "additionalProperties": False,
        },
    },
}]


def config_defaults():
    try:
        data = json.loads((APP_DATA / "config.json").read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return str(data.get("ollama_url") or HOST), str(data.get("model") or MODEL)
    except (OSError, ValueError):
        pass
    return HOST, MODEL


def check(host: str, model: str, *, agent_factory=LocalAgent) -> int:
    host = host.rstrip("/")
    if host not in LOCAL_HOSTS or not model.strip():
        print("FAIL: select a local Ollama address and nonempty model name.")
        return 2
    try:
        with tempfile.TemporaryDirectory(prefix="smartagent_diagnostic_") as temp:
            agent = agent_factory(Path(temp), model, host, lambda *_: None,
                                  lambda *_: False, threading.Event(), max_steps=1)
            response = agent._ask_model([
                {"role": "system", "content": "Call ping_tool exactly once with value ok. Do not answer in text."},
                {"role": "user", "content": "Use ping_tool with the value ok."},
            ], PING_TOOLS)
            calls = response.get("tool_calls")
            if not isinstance(calls, list) or len(calls) != 1:
                raise ValueError("expected exactly one structured tool call")
            call = calls[0]
            if not isinstance(call, dict) or not isinstance(call.get("function"), dict):
                raise ValueError("malformed tool call")
            function = call["function"]
            args = function.get("arguments")
            if isinstance(args, str):
                args = json.loads(args)
            if function.get("name") != "ping_tool" or args != {"value": "ok"}:
                raise ValueError("wrong tool name or arguments")
    except Exception as exc:
        print(f"FAIL: {type(exc).__name__}: {str(exc)[:300]}")
        return 1
    print("PASS: the configured model returned the exact structured ping_tool call. No tool was run.")
    return 0


def main() -> int:
    host, model = config_defaults()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=host, help="Local Ollama URL")
    parser.add_argument("--model", default=model, help="Installed model tag")
    args = parser.parse_args()
    return check(args.host, args.model)


if __name__ == "__main__":
    raise SystemExit(main())
