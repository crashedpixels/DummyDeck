"""Tests for actions, sequences and profile validation."""

from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from actions import ActionExecutor  # noqa: E402
from integrations import REGISTRY  # noqa: E402
from profiles import ProfileStore  # noqa: E402


def run(coro):
    return asyncio.run(coro)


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

    def test_old_webhooks_and_commands(self) -> None:
        clean = ProfileStore._validate_action
        url = "http://127.0.0.1:18765/api/action?token=secret"
        self.assertEqual(clean({"type": "webhook", "url": url, "body": {"type": "expression", "name": "Angry"}}),
                         {"type": "dummytuber", "op": "expression", "mode": "toggle", "name": "Angry"})
        self.assertEqual(clean({"type": "webhook", "url": url, "body": '{"type": "center"}'}), {"type": "dummytuber", "op": "center"})
        self.assertEqual(clean({"type": "webhook", "url": url, "body": {"type": "deck_press"}}), {"type": "none", "was": "http://127.0.0.1:18765/api/action"})
        self.assertEqual(clean({"type": "webhook", "url": "https://me:pw@x.test/hook?key=secret", "headers": {"Authorization": "secret"}, "body": "hi"}),
                         {"type": "none", "was": "https://x.test/hook"})
        self.assertEqual(clean({"type": "webhook"}), {"type": "none"})
        self.assertEqual(clean({"type": "webhook", "url": "http://[bad"}), {"type": "none"})
        self.assertEqual(clean({"type": "shell", "value": "notify-send hi"}), {"type": "none", "was": "notify-send hi"})
        self.assertEqual(clean({"type": "youtube", "op": "poll_end"}), {"type": "none", "was": "YouTube: poll end"})
        for removed in ("webhook", "shell", "youtube"):
            self.assertIn("Unsupported", run(ActionExecutor().execute({"type": removed, "value": "true"})).message)

    def _btn(self, action):
        return [{"id": "p", "rows": 1, "cols": 1, "buttons": [{"id": "b", "action": action}]}]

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
