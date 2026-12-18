import io
import contextlib
import tempfile
import unittest
import zipfile
from pathlib import Path

import check_ollama
from prepare_windows_lock import lock_wheels, file_hash


class FakeAgent:
    response = {}
    def __init__(self, *args, **kwargs):
        pass
    def _ask_model(self, messages, tools):
        return self.response


class ReleaseTests(unittest.TestCase):
    def run_check(self, response):
        FakeAgent.response = response
        with contextlib.redirect_stdout(io.StringIO()):
            return check_ollama.check(check_ollama.HOST, check_ollama.MODEL, agent_factory=FakeAgent)

    def test_ping_exact(self):
        self.assertEqual(self.run_check({"tool_calls": [{"function": {"name": "ping_tool", "arguments": '{"value":"ok"}'}}]}), 0)
        self.assertNotEqual(self.run_check({"tool_calls": [{"function": {"name": "other_tool", "arguments": "{}"}}]}), 0)
        self.assertNotEqual(self.run_check({"content": "done"}), 0)
        self.assertNotEqual(self.run_check({"tool_calls": [{"function": {"name": "ping_tool", "arguments": '{"value":"bad"}'}}]}), 0)

    def test_nonlocal_address_refused(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertNotEqual(check_ollama.check("https://example.test", "m", agent_factory=FakeAgent), 0)

    def test_wheel_lock_uses_hash_and_metadata(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            wheel = base / "demo-1.2.3-py3-none-any.whl"
            with zipfile.ZipFile(wheel, "w") as zf:
                zf.writestr("demo-1.2.3.dist-info/METADATA", "Metadata-Version: 2.1\nName: Demo\nVersion: 1.2.3\n")
            lock = base / "requirements.lock"
            lock_wheels(base, lock)
            self.assertIn(f"demo==1.2.3 --hash=sha256:{file_hash(wheel)}", lock.read_text())
