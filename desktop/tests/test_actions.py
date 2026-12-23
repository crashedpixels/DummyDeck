"""Tests for action parsing, per-OS key mapping, webhooks and profile validation."""

from __future__ import annotations

import asyncio
import http.server
import json
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from actions import ActionExecutor  # noqa: E402
from integrations import REGISTRY  # noqa: E402
from profiles import ProfileStore  # noqa: E402


def run(coro):
    return asyncio.run(coro)


class _Handler(http.server.BaseHTTPRequestHandler):
    seen: list = []

    def do_POST(self):  # noqa: N802
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        _Handler.seen.append((self.command, dict(self.headers), body))
        self.send_response(200 if self.path == "/ok" else 500)
        self.end_headers()

    do_PUT = do_GET = do_POST

    def log_message(self, *a):
        pass


class WebhookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.httpd = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()

    def setUp(self) -> None:
        _Handler.seen.clear()

    def test_headers_and_json_body(self) -> None:
        res = run(
            ActionExecutor().execute(
                {
                    "type": "webhook",
                    "url": self.base + "/ok",
                    "body": '{"entity_id": "light.studio"}',
                    "headers": {"Authorization": "Bearer abc"},
                }
            )
        )
        self.assertTrue(res.ok, res.message)
        method, headers, body = _Handler.seen[0]
        self.assertEqual(method, "POST")
        self.assertEqual(headers["Authorization"], "Bearer abc")
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(json.loads(body), {"entity_id": "light.studio"})

    def test_plain_text_body(self) -> None:
        run(ActionExecutor().execute({"type": "webhook", "url": self.base + "/ok", "body": "hello"}))
        self.assertTrue(_Handler.seen[0][1]["Content-Type"].startswith("text/plain"))

    def test_http_error(self) -> None:
        res = run(ActionExecutor().execute({"type": "webhook", "url": self.base + "/fail", "method": "PUT"}))
        self.assertFalse(res.ok)
        self.assertIn("500", res.message)

    def test_rejects_non_http(self) -> None:
        self.assertFalse(run(ActionExecutor().execute({"type": "webhook", "url": "file:///etc/passwd"})).ok)


class ExecutorLogicTests(unittest.TestCase):
    def test_multi_runs_steps_and_reports_page(self) -> None:
        res = run(
            ActionExecutor().execute(
                {"type": "multi", "steps": [{"type": "delay", "value": 1}, {"type": "page", "value": "two"}]}
            )
        )
        self.assertTrue(res.ok)
        self.assertEqual(res.switch_profile_id, "two")

    def test_multi_stops_on_failure(self) -> None:
        res = run(ActionExecutor().execute({"type": "multi", "steps": [{"type": "nope"}, {"type": "delay"}]}))
        self.assertFalse(res.ok)
        self.assertIn("Step 1", res.message)

    def test_shell_disabled_by_default(self) -> None:
        self.assertFalse(run(ActionExecutor().execute({"type": "shell", "value": "true"})).ok)

    def test_shell_enabled(self) -> None:
        self.assertTrue(run(ActionExecutor(allow_shell=True).execute({"type": "shell", "value": "true"})).ok)


class OptionalStepTests(unittest.TestCase):
    def test_only_required_steps_stop_a_sequence(self) -> None:
        steps = [{"type": "none", "optional": True}, {"type": "delay", "value": 0}]
        res = asyncio.run(ActionExecutor().execute({"type": "multi", "steps": steps}))
        self.assertTrue(res.ok)
        self.assertIn("step 1 failed", res.message)
        steps[0].pop("optional")
        self.assertFalse(asyncio.run(ActionExecutor().execute({"type": "multi", "steps": steps})).ok)


class ProfileValidationTests(unittest.TestCase):
    def test_old_deckycord_pads_go_through_discord(self) -> None:
        self.assertEqual(ProfileStore._validate_action({"type": "deckycord", "op": "join", "channel": "x"}), {"type": "discord", "op": "in_call"})

    def test_old_key_presses(self) -> None:
        def clean(*steps):
            return ProfileStore._validate_action(steps[0] if len(steps) == 1 else {"type": "multi", "steps": list(steps)})

        self.assertEqual(clean({"type": "hotkey", "value": "media_play_pause"}), {"type": "music", "op": "play"})
        self.assertEqual(clean({"type": "hotkey", "value": "Volume_Up"}), {"type": "music", "op": "volume_up"})
        self.assertEqual(clean({"type": "hotkey", "value": "ctrl+shift+m"}), {"type": "none", "was": "ctrl+shift+m"})
        self.assertEqual(clean({"type": "text", "value": "mute"}), {"type": "none", "was": "mute"})
        res = run(ActionExecutor().execute(clean({"type": "hotkey", "value": "f5"})))
        self.assertFalse(res.ok)
        self.assertIn("f5", res.message)
        # The other steps of a sequence still run
        res = run(ActionExecutor().execute(clean({"type": "text", "value": "hi"}, {"type": "page", "value": "two"})))
        self.assertEqual((res.ok, res.switch_profile_id), (True, "two"))

    def _btn(self, action):
        return [{"id": "p", "rows": 1, "cols": 1, "buttons": [{"id": "b", "action": action}]}]

    def test_webhook_headers(self) -> None:
        out = ProfileStore.validate_profiles(self._btn({"type": "webhook", "url": "http://x", "headers": {"A": 1}}))
        self.assertEqual(out[0]["buttons"][0]["action"]["headers"], {"A": "1"})
        with self.assertRaises(ValueError):
            ProfileStore.validate_profiles(self._btn({"type": "webhook", "url": "http://x", "headers": ["x"]}))

    def test_delay_coerced(self) -> None:
        out = ProfileStore.validate_profiles(self._btn({"type": "delay", "value": "99999"}))
        self.assertEqual(out[0]["buttons"][0]["action"]["value"], 30000)

    def test_multi_depth_limited(self) -> None:
        a = {"type": "delay", "value": 1}
        for _ in range(6):
            a = {"type": "multi", "steps": [a]}
        with self.assertRaises(ValueError):
            ProfileStore.validate_profiles(self._btn(a))

    def test_sample_profiles_are_valid(self) -> None:
        path = Path(__file__).resolve().parents[1] / "profiles.json"
        for page in ProfileStore.validate_profiles(json.loads(path.read_text(encoding="utf-8"))):
            for pad in page["buttons"]:
                action = pad["action"]
                self.assertNotEqual(action["type"], "none", pad["label"])
                if action["type"] in REGISTRY:
                    self.assertIn(action["op"], REGISTRY[action["type"]].ops, pad["label"])


if __name__ == "__main__":
    unittest.main()
