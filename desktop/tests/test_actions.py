"""Tests for action parsing, per-OS key mapping, webhooks and profile validation."""

from __future__ import annotations

import asyncio
import http.server
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import dbusproto  # noqa: E402
import linux_keys  # noqa: E402
import actions  # noqa: E402
from actions import ActionExecutor, parse_combo  # noqa: E402
from profiles import ProfileStore  # noqa: E402


def run(coro):
    return asyncio.run(coro)


class KeyMappingTests(unittest.TestCase):
    def test_parse_combo_aliases(self) -> None:
        self.assertEqual(parse_combo("Control+Shift+M"), ["ctrl", "shift", "m"])
        self.assertEqual(parse_combo("cmd+return"), ["win", "enter"])
        self.assertEqual(parse_combo("media_play_pause"), ["playpause"])
        self.assertEqual(parse_combo("ctrl++"), ["ctrl", "+"])

    def test_parse_combo_rejects_unknown(self) -> None:
        with self.assertRaises(ValueError):
            parse_combo("ctrl+banana")
        with self.assertRaises(ValueError):
            parse_combo("  ")

    def test_xdotool(self) -> None:
        self.assertEqual(actions.xdotool_key_cmd(parse_combo("ctrl+alt+f13"))[-1], "ctrl+alt+F13")
        self.assertEqual(actions.xdotool_key_cmd(parse_combo("volume_up"))[-1], "XF86AudioRaiseVolume")
        self.assertEqual(actions.xdotool_key_cmd(parse_combo("super+page_up"))[-1], "super+Page_Up")

    def test_wtype(self) -> None:
        self.assertEqual(
            actions.wtype_key_cmd(parse_combo("ctrl+shift+m")),
            ["wtype", "-M", "ctrl", "-M", "shift", "-k", "m", "-m", "shift", "-m", "ctrl"],
        )

    def test_macos_uses_key_codes_for_named_keys(self) -> None:
        # The original code typed the letters "f", "1", "3" for F13.
        self.assertEqual(
            actions.macos_key_script(parse_combo("f13")),
            'tell application "System Events" to key code 105',
        )
        self.assertEqual(
            actions.macos_key_script(parse_combo("cmd+shift+s")),
            'tell application "System Events" to keystroke "s" using {command down, shift down}',
        )
        self.assertIn("output muted", actions.macos_key_script(parse_combo("volume_mute")))
        self.assertIsNone(actions.macos_key_script(parse_combo("media_play_pause")))

    def test_applescript_escaping(self) -> None:
        self.assertEqual(actions.applescript_string('a"b\\c'), '"a\\"b\\\\c"')

    def test_windows_events(self) -> None:
        self.assertEqual(
            actions.windows_key_events(parse_combo("ctrl+shift+m")),
            [(0x11, False), (0x10, False), (0x4D, False), (0x4D, True), (0x10, True), (0x11, True)],
        )
        self.assertEqual(actions.windows_vk("f13"), 0x7C)
        self.assertEqual(actions.windows_vk("playpause"), 0xB3)


class FakeExecutor(ActionExecutor):
    def __init__(self, tools=(), sent=None, **kw) -> None:
        super().__init__(**kw)
        self.sent = sent
        self._media = mock.Mock(press=mock.AsyncMock(return_value="spotify"))
        self.tools = set(tools)
        self.commands = []

    def _which(self, name):
        return f"/usr/bin/{name}" if name in self.tools else None

    def _run(self, cmd, timeout=5):
        self.commands.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    async def _send_linux_keys(self, chords, typing):  # never press keys on the computer the tests run on
        if self.sent is None:
            raise linux_keys.Unsupported("test")
        self.sent += chords


@mock.patch.object(actions, "SYSTEM", "linux")
@mock.patch.object(actions, "pyautogui", None)
class LinuxExecutorTests(unittest.TestCase):
    def setUp(self) -> None:
        env = mock.patch.dict("os.environ", {"DISPLAY": ":0"}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        for k in ("WAYLAND_DISPLAY", "XDG_SESSION_TYPE"):
            p = mock.patch.dict("os.environ")
            p.start()
            self.addCleanup(p.stop)
            import os

            os.environ.pop(k, None)

    def test_media_keys_go_to_the_player(self) -> None:
        ex = FakeExecutor()
        res = run(ex.execute({"type": "hotkey", "value": "media_play_pause"}))
        self.assertEqual((res.ok, res.message), (True, "Media: spotify"))
        ex._media.press.assert_awaited_once_with("playpause")
        ex._media.press.return_value = None
        self.assertFalse(run(ex.execute({"type": "hotkey", "value": "media_next"})).ok)
        # Without D-Bus it's a key like any other
        ex = FakeExecutor(sent=[])
        ex._media.press.side_effect = OSError("no bus")
        self.assertTrue(run(ex.execute({"type": "hotkey", "value": "media_next"})).ok)
        self.assertEqual(ex.sent, [[0x1008FF17]])

    def test_nothing_to_install(self) -> None:
        ex = FakeExecutor(tools={"xdotool"}, sent=[])
        for action, chords in (
            ({"type": "hotkey", "value": "ctrl+shift+m"}, [[0xFFE3, 0xFFE1, ord("m")]]),
            ({"type": "hotkey", "value": "volume_up"}, [[0x1008FF13]]),
            ({"type": "hotkey", "value": "f13"}, [[0xFFCA]]),
            ({"type": "text", "value": "aé✓\r\n"}, [[0x61], [0xE9], [0x01002713], [0xFF0D]]),
        ):
            ex.sent = []
            self.assertTrue(run(ex.execute(action)).ok)
            self.assertEqual(ex.sent, chords)
        self.assertEqual(ex.commands, [])

    def test_volume_falls_back_to_wpctl(self) -> None:
        ex = FakeExecutor(tools={"wpctl"})
        run(ex.execute({"type": "hotkey", "value": "volume_down"}))
        self.assertEqual(ex.commands, [["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "5%-"]])

    def test_hotkey_xdotool(self) -> None:
        ex = FakeExecutor(tools={"xdotool"})
        self.assertTrue(run(ex.execute({"type": "hotkey", "value": "ctrl+shift+m"})).ok)
        self.assertEqual(ex.commands[0][-1], "ctrl+shift+m")

    def test_wayland_uses_wtype(self) -> None:
        import os

        os.environ["WAYLAND_DISPLAY"] = "wayland-0"
        ex = FakeExecutor(tools={"wtype", "xdotool"})
        run(ex.execute({"type": "text", "value": "héllo ✓"}))
        self.assertEqual(ex.commands, [["wtype", "--", "héllo ✓"]])

    def test_no_way_to_press_keys(self) -> None:
        import os

        self.assertIn("No desktop session", run(FakeExecutor().execute({"type": "hotkey", "value": "ctrl+c"})).message)
        os.environ["WAYLAND_DISPLAY"] = "wayland-0"
        self.assertIn("wtype", run(FakeExecutor().execute({"type": "text", "value": "x"})).message)

    def test_bad_key_reports_error(self) -> None:
        res = run(FakeExecutor(tools={"xdotool"}).execute({"type": "hotkey", "value": "ctrl+nope"}))
        self.assertFalse(res.ok)
        self.assertIn("Unknown key", res.message)


class FakePortalBus:
    """A session bus with a desktop that has (or lacks) the remote desktop portal."""

    def __init__(self, answer=0, portal=True) -> None:
        self.answer, self.portal = answer, portal  # 0: allowed, 1: cancelled, None: nobody answers
        self.keys, self.tokens = [], []

    async def on_client(self, reader, writer) -> None:
        try:
            await reader.readline()
            writer.write(b"OK 0\r\n")
            await reader.readline()
            self.writer = writer
            while True:
                msg = await dbusproto.read_message(reader)
                member, reply = msg.fields["member"], ("", ())
                if member == "Hello":
                    reply = ("s", (":1.42",))
                elif msg.fields.get("interface") == linux_keys.REMOTE and not self.portal:
                    writer.write(dbusproto.encode(dbusproto.ERROR, 1, "s", ("No such interface",), reply_to=msg.serial, error="x.UnknownMethod"))
                    continue
                elif member == "NotifyKeyboardKeysym":
                    self.keys.append(tuple(msg.body[2:]))
                elif member in {"CreateSession", "SelectDevices", "Start"}:
                    options = msg.body[-1]
                    path = f"{linux_keys.PORTAL_PATH}/request/1_42/{options['handle_token']}"
                    reply = ("o", (path,))
                    code, results = 0, {}
                    if member == "CreateSession":
                        results = {"session_handle": ("s", "/session/1")}
                    elif member == "SelectDevices":
                        self.tokens.append(options.get("restore_token"))
                    else:
                        code, results = self.answer, {"devices": ("u", 1), "restore_token": ("s", f"token{len(self.tokens)}")}
                    if code is not None:
                        # Before the reply, as can happen
                        writer.write(dbusproto.encode(dbusproto.SIGNAL, 1, "ua{sv}", (code, results), path=path, member="Response", interface="r"))
                writer.write(dbusproto.encode(dbusproto.REPLY, 1, *reply, reply_to=msg.serial))
        except (EOFError, ConnectionError):
            pass
        finally:
            writer.close()

    def end_session(self) -> None:
        self.writer.write(dbusproto.encode(dbusproto.SIGNAL, 1, path="/session/1", member="Closed", interface="s"))


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux only")
class PortalKeyboardTests(unittest.IsolatedAsyncioTestCase):
    async def use(self, bus: FakePortalBus) -> linux_keys.PortalKeyboard:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        server = await asyncio.start_unix_server(bus.on_client, tmp.name + "/bus")
        self.addCleanup(server.close)
        env = mock.patch.dict("os.environ", {"DBUS_SESSION_BUS_ADDRESS": f"unix:path={tmp.name}/bus"})
        env.start()
        self.addCleanup(env.stop)
        self.saved = []
        keyboard = linux_keys.PortalKeyboard(lambda: self.saved[-1] if self.saved else "", self.saved.append)
        self.addAsyncCleanup(keyboard.close)
        return keyboard

    async def test_asks_once_and_remembers(self) -> None:
        bus = FakePortalBus()
        keyboard = await self.use(bus)
        await keyboard.send([[0xFFE3, 0x61], [0x62]])
        self.assertEqual(bus.keys, [(0xFFE3, 1), (0x61, 1), (0x61, 0), (0xFFE3, 0), (0x62, 1), (0x62, 0)])
        await keyboard.send([[0x63]])
        self.assertEqual((bus.tokens, self.saved), ([None], ["token1"]))
        bus.end_session()  # the user stopped it in the desktop's menu
        for _ in range(100):
            if not keyboard._session:
                break
            await asyncio.sleep(0.01)
        await keyboard.send([[0x64]])
        self.assertEqual((bus.tokens, self.saved), ([None, "token1"], ["token1", "token2"]))

    async def test_refused_unanswered_and_missing(self) -> None:
        bus = FakePortalBus(answer=1)
        keyboard = await self.use(bus)
        with self.assertRaises(linux_keys.NotAllowed):
            await keyboard.send([[0x61]])
        bus.answer = None
        with mock.patch.object(linux_keys, "ANSWER_SECONDS", 0.3):
            first = asyncio.create_task(keyboard.send([[0x61]]))
            await asyncio.sleep(0.1)
            with self.assertRaisesRegex(linux_keys.NotAllowed, "is asking"):
                await keyboard.send([[0x61]])
            with self.assertRaisesRegex(linux_keys.NotAllowed, "Nobody"):
                await first
        bus.portal = False
        with self.assertRaises(linux_keys.Unsupported):
            await keyboard.send([[0x61]])
        self.assertEqual(bus.keys, [])


@mock.patch.object(actions, "SYSTEM", "darwin")
class MacExecutorTests(unittest.TestCase):
    def test_text_via_osascript(self) -> None:
        ex = FakeExecutor(tools={"osascript"})
        run(ex.execute({"type": "text", "value": 'say "hi"'}))
        self.assertEqual(ex.commands[0][2], 'tell application "System Events" to keystroke "say \\"hi\\""')

    @mock.patch.object(actions, "pyautogui", None)
    def test_media_key_without_pyautogui(self) -> None:
        res = run(FakeExecutor(tools={"osascript"}).execute({"type": "hotkey", "value": "media_next"}))
        self.assertFalse(res.ok)
        self.assertIn("pyautogui", res.message)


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
        steps = [{"type": "text", "value": "", "optional": True}, {"type": "delay", "value": 0}]
        res = asyncio.run(ActionExecutor().execute({"type": "multi", "steps": steps}))
        self.assertTrue(res.ok)
        self.assertIn("step 1 failed", res.message)
        steps[0].pop("optional")
        self.assertFalse(asyncio.run(ActionExecutor().execute({"type": "multi", "steps": steps})).ok)


class ProfileValidationTests(unittest.TestCase):
    def test_old_deckycord_pads_go_through_discord(self) -> None:
        self.assertEqual(ProfileStore._validate_action({"type": "deckycord", "op": "join", "channel": "x"}), {"type": "discord", "op": "in_call"})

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
        ProfileStore.validate_profiles(json.loads(path.read_text()))


if __name__ == "__main__":
    unittest.main()
