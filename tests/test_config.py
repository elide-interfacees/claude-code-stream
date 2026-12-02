import stat
import threading
import time
import unittest
from unittest import mock

import helper
from helper import STREAM, cs


class Config(helper.Case):
    def test_many_threads_never_lose_or_tear_a_write(self) -> None:
        stop, torn = threading.Event(), []

        def reader() -> None:
            while not stop.is_set():
                if cs.load().get("secret") != helper.SECRET:
                    torn.append(1)

        def writer(who: int) -> None:
            for count in range(40):
                cs.save(**{f"key-{who}-{count}": count})

        readers = [threading.Thread(target=reader) for _ in range(4)]
        writers = [threading.Thread(target=writer, args=(who,)) for who in range(12)]
        for thread in readers + writers:
            thread.start()
        for thread in writers:
            thread.join()
        stop.set()
        for thread in readers:
            thread.join()
        held = cs.load()
        self.assertEqual(torn, [])
        self.assertEqual(sum(key.startswith("key-") for key in held), 12 * 40)
        self.assertEqual(held["secret"], helper.SECRET)
        self.assertEqual(sorted(path.name for path in cs.HOME.iterdir()), ["config.json", "lock"])
        self.assertNotIn("cannot be read", self.printed())

    def test_private_from_the_start(self) -> None:
        self.assertEqual(stat.S_IMODE(cs.CONFIG.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(cs.HOME.stat().st_mode), 0o700)
        modes = []
        replace = cs.os.replace

        def watched(fresh, target):
            modes.append(stat.S_IMODE(cs.os.stat(fresh).st_mode))
            replace(fresh, target)

        with mock.patch.object(cs.os, "replace", watched):
            cs.save(more=1)
        self.assertEqual(modes, [0o600])

    def test_unreadable_file_is_empty_with_one_warning(self) -> None:
        for broken in ('{"secret": "swh_', "[1, 2]", "\x00\x01", ""):
            cs.CONFIG.write_text(broken)
            cs.warned_unreadable = False
            with self.subTest(broken):
                self.assertEqual(cs.load(), {})
                self.assertEqual(cs.load(), {})
        self.assertEqual(self.printed().count("cannot be read"), 4)
        cs.save(secret="swh_again")
        self.assertEqual(cs.load(), {"secret": "swh_again"})

    def test_missing_file_is_empty_without_a_warning(self) -> None:
        cs.CONFIG.unlink()
        self.assertEqual(cs.load(), {})
        self.assertEqual(self.printed(), "")

    def test_refresh_token_is_spent_once(self) -> None:
        held = cs.load()["stream"]
        cs.save(stream={**held, "expires_at": time.time() - 10})
        tokens: list[str] = []
        threads = [threading.Thread(target=lambda: tokens.append(cs.access_token())) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(tokens, ["fresh-1"] * 8)
        self.assertEqual(len(STREAM.refreshes), 1)
        self.assertIn("refresh_token=r1", STREAM.refreshes[0])
        self.assertEqual(cs.load()["stream"]["refresh"], "r2")

    def test_not_signed_in_is_an_error_not_an_exit(self) -> None:
        cs.save(stream=None)
        with self.assertRaises(cs.StreamAuth):
            cs.access_token()
        cs.save(stream={"url": "https://elsewhere.example/mcp", "access": "x", "expires_at": time.time() + 999})
        with self.assertRaisesRegex(cs.StreamAuth, "claude-stream login"):
            cs.stream("list_folders")

    def test_settings(self) -> None:
        self.assertIsNone(cs.settings_problem())
        self.assertEqual((cs.PORT, cs.TAG, cs.FOLDER, cs.ANSWER_WAIT_SECONDS), (8787, "[ring]", "Claude Code", 900))
        for env, check in (
            ({"CLAUDE_STREAM_PORT": "9001", "PORT": "1"}, lambda m: m.PORT == 9001),
            ({"PORT": "9002"}, lambda m: m.PORT == 9002),
            ({"CLAUDE_STREAM_PORT": "http"}, lambda m: "CLAUDE_STREAM_PORT" in m.settings_problem()),
            ({"CLAUDE_STREAM_PORT": "0"}, lambda m: "CLAUDE_STREAM_PORT" in m.settings_problem()),
            ({"CLAUDE_STREAM_PORT": "70000"}, lambda m: "CLAUDE_STREAM_PORT" in m.settings_problem()),
            ({"STREAM_ANSWER_WAIT": "soon"}, lambda m: "STREAM_ANSWER_WAIT" in m.settings_problem()),
            ({"STREAM_RING_TAG": ""}, lambda m: m.TAG == "[ring]"),
            ({"STREAM_RING_TAG": "   "}, lambda m: m.TAG == "[ring]"),
            ({"STREAM_RING_TAG": "/!#"}, lambda m: m.TAG == "[ring]"),
            ({"STREAM_RING_TAG": "/clear"}, lambda m: m.TAG == "clear"),
            ({"STREAM_RING_TAG": "!rm -rf\n#x"}, lambda m: m.TAG == "rm -rf #x"),
            ({"STREAM_RING_TAG": "(voice)"}, lambda m: m.TAG == "(voice)" and "(voice)" in m.HEARS),
            ({"STREAM_FOLDER": "  My   Bot "}, lambda m: m.FOLDER == "My Bot" and "Sent to My Bot." in m.INSTRUCTION),
            ({"STREAM_FOLDER": "x" * 30}, lambda m: len(m.INSTRUCTION) <= 140 and m.settings_problem() is None),
            ({"STREAM_FOLDER": "Dr. Code"}, lambda m: "STREAM_FOLDER" in m.settings_problem()),
        ):
            with self.subTest(env), mock.patch.dict(cs.os.environ, env):
                self.assertTrue(check(helper.load_script("claude_stream_settings")))
        self.assertLess(len(cs.HEARS), 700, "the intro must stay under the length Claude Code shows in full")
        self.assertNotIn("\n", cs.HEARS)


class Folder(helper.Case):
    def notes(self) -> list[tuple[str, str, str]]:
        return [(note["folder_id"], note["title"], note["content"]) for note in STREAM.notes]

    def test_saves_a_note_under_what_was_said(self) -> None:
        self.assertTrue(cs.note("Claude Code,\nrun the tests", "Claude Code: 12 passed."))
        self.assertEqual(self.notes(), [("f1", "Claude Code, run the tests", "Claude Code: 12 passed.")])
        self.assertEqual(STREAM.calls, ["create_note"])

    def test_long_answers_are_clipped_to_streams_limit(self) -> None:
        cs.note("word " * 200, "Claude Code: " + "word " * 2000)
        folder, title, content = self.notes()[0]
        self.assertLessEqual(len(title.split()) + len(content.split()), 1000)

    def test_folder_gone_is_found_again_and_the_note_retried_once(self) -> None:
        STREAM.folders = [{"id": "f9", "title": "claude code", "instruction": cs.INSTRUCTION}]
        self.assertTrue(cs.note("said", "Claude Code: answer"))
        self.assertEqual(self.notes(), [("f9", "said", "Claude Code: answer")])
        self.assertEqual(STREAM.calls, ["create_note", "list_folders", "create_note"])
        self.assertEqual(cs.load()["folder"], {"id": "f9", "name": "Claude Code", "url": helper.STREAM_URL})

    def test_folder_deleted_is_created_again(self) -> None:
        STREAM.folders = []
        self.assertTrue(cs.note("said", "Claude Code: answer"))
        self.assertEqual(STREAM.calls, ["create_note", "list_folders", "create_folder", "create_note"])
        self.assertEqual(STREAM.folders[0]["instruction"], cs.INSTRUCTION)
        self.assertEqual(self.notes()[0][0], STREAM.folders[0]["id"])

    def test_a_refusal_that_is_not_about_the_folder_is_one_line(self) -> None:
        STREAM.fail = "refuse"
        self.assertFalse(cs.note("said", "Claude Code: answer"))
        self.assertEqual(self.printed().count("could not save to Stream"), 1)
        self.assertIn("refused for a test", self.printed())

    def test_sign_in_no_longer_valid_says_what_to_run(self) -> None:
        STREAM.fail = "auth"
        self.assertFalse(cs.note("said", "Claude Code: answer"))
        self.assertIn("Run: claude-stream login", self.printed())
        self.assertEqual(self.printed().count("\n"), 1)

    def test_stream_down_is_one_line(self) -> None:
        STREAM.fail = "down"
        self.assertFalse(cs.note("said", "Claude Code: answer"))
        self.assertIn("could not save to Stream: Stream answered HTTP 500", self.printed())

    def test_cached_folder_is_for_this_name_and_this_stream(self) -> None:
        self.assertEqual(cs.folder_id(), "f1")
        self.assertEqual(STREAM.calls, [])
        for stale in ({"id": "f1", "name": "Hermes", "url": helper.STREAM_URL}, {"id": "f1", "name": "Claude Code", "url": "https://x/mcp"},
                      {"id": "", "name": "Claude Code", "url": helper.STREAM_URL}, "f1", None):
            cs.save(folder=stale)
            STREAM.calls.clear()
            with self.subTest(stale):
                self.assertEqual(cs.folder_id(), "f1")
                self.assertEqual(STREAM.calls, ["list_folders"])

    def test_with_one_title_twice_the_forwarding_folder_wins(self) -> None:
        STREAM.folders = [{"id": "plain", "title": "Claude Code", "instruction": "Notes about Claude Code"},
                          {"id": "other", "title": "Claude Codex", "instruction": cs.INSTRUCTION},
                          {"id": "mine", "title": "CLAUDE  code", "instruction": cs.HEARS_ME + ", so only say Sent."}]
        self.assertEqual(cs.ensure_folder(), "mine")
        self.assertEqual(STREAM.calls, ["list_folders"])

    def test_folder_with_another_instruction_is_refused_not_overwritten(self) -> None:
        STREAM.folders = [{"id": "plain", "title": "Claude Code", "instruction": "My notes. When I talk to Claude Code, it already hears me"}]
        with self.assertRaisesRegex(cs.StreamError, "different instruction"):
            cs.ensure_folder()
        self.assertEqual(STREAM.calls, ["list_folders"])
        self.assertIsNone(cs.load()["folder"])

    def test_failure_note(self) -> None:
        cs.tell("Claude Code, deploy", "no session is connected.")
        self.assertEqual(self.notes(), [("f1", "Claude Code, deploy", "Claude Code: I could not take that just now: no session is connected.")])


class Choosing(helper.Case):
    live = [
        {"sessionId": "aaaa1111-0000", "name": "api", "pid": 1, "status": "idle", "cwd": "/a"},
        {"sessionId": "bbbb2222-0000", "name": "1", "pid": 2, "status": "idle", "cwd": "/b"},
        {"sessionId": "cccc3333-0000", "name": "aaaa", "pid": 3, "status": "busy", "cwd": "/c"},
        {"sessionId": "12345678-0000", "name": "web", "pid": 4, "status": "idle", "cwd": "/d"},
    ]

    def test_name_wins_over_number_wins_over_id(self) -> None:
        for which, expected in (("api", "aaaa1111-0000"), ("1", "bbbb2222-0000"), ("2", "bbbb2222-0000"), ("4", "12345678-0000"),
                                ("aaaa", "cccc3333-0000"), ("aaaa1", "aaaa1111-0000"), ("1234", "12345678-0000"), ("web", "12345678-0000")):
            with self.subTest(which):
                self.assertEqual(cs.pick(which, self.live)["sessionId"], expected)

    def test_no_guessing(self) -> None:
        twins = self.live + [{"sessionId": "dddd4444-0000", "name": "api", "pid": 5, "status": "idle", "cwd": "/e"}]
        for which, live in (("nothing", self.live), ("aaa", self.live), ("0", self.live), ("9", self.live), ("api", twins), ("", self.live)):
            with self.subTest(which), self.assertRaises(SystemExit):
                cs.pick(which, live)
        with self.assertRaises(SystemExit):
            cs.pick("api", [])

    def test_never_asks_without_a_terminal(self) -> None:
        with mock.patch.object(cs.sys, "stdin", mock.Mock(isatty=lambda: False)), mock.patch("builtins.input", side_effect=AssertionError("asked")):
            with self.assertRaisesRegex(SystemExit, "claude-stream connect"):
                cs.pick(None, self.live)
            with self.assertRaisesRegex(SystemExit, "claude-stream secret"):
                cs.ask_secret()

    def test_secret_is_asked_until_it_looks_like_one(self) -> None:
        answers = iter(["", "hunter2", "https://my.ts.net", "  swh_real_secret  "])
        with mock.patch.object(cs.sys, "stdin", mock.Mock(isatty=lambda: True)), \
                mock.patch.object(cs.getpass, "getpass", lambda prompt: next(answers)):
            cs.ask_secret()
        self.assertEqual(cs.load()["secret"], "swh_real_secret")
        self.assertEqual(self.printed().count("starts with swh_"), 3)


class Address(helper.Case):
    def test_canonical_https_only(self) -> None:
        for address, expected in (
            ("https://Mac.Tail1234.ts.net", "https://mac.tail1234.ts.net/"),
            ("  https://mac.ts.net/hook?x=1#y ", "https://mac.ts.net/hook"),
            ("https://mac.ts.net:8443/", "https://mac.ts.net:8443/"),
            ("http://mac.ts.net", ""), ("mac.ts.net", ""), ("https://", ""), ("ftp://mac.ts.net", ""), ("", ""),
        ):
            with self.subTest(address):
                self.assertEqual(cs.webhook_url(address), expected)

    def test_refuses_what_cannot_work(self) -> None:
        for address, expected in (("http://mac.ts.net", "https://"), ("https://four-random-words.trycloudflare.com", "quick tunnel"),
                                  ("https://ab12.ngrok-free.app/x", "quick tunnel"), ("https://ab12.ngrok-free.dev", "quick tunnel")):
            with self.subTest(address), self.assertRaisesRegex(SystemExit, expected):
                cs.check(address)

    def test_needs_this_listener_running(self) -> None:
        with mock.patch.object(cs, "PORT", 1):
            with self.assertRaisesRegex(SystemExit, "not listening on port 1"):
                cs.check("https://mac.ts.net")

    def test_tells_this_listener_from_another(self) -> None:
        with helper.listening() as server, helper.listening() as other, mock.patch.object(cs, "PORT", server.server_port):
            self.assertEqual(cs.answering(), server.instance)
            cs.save(listener={"id": other.instance})
            with self.assertRaisesRegex(SystemExit, "not listening"):
                cs.check("https://mac.ts.net")
            cs.save(listener={"id": server.instance})
            reached = other

            def through_the_tunnel(url, timeout):
                return cs.urllib.request.build_opener().open(f"http://127.0.0.1:{reached.server_port}/", timeout=timeout)

            with mock.patch.object(cs.urllib.request, "urlopen", through_the_tunnel):
                with self.assertRaisesRegex(SystemExit, r"answered \(HTTP 405\), but not from this listener"):
                    cs.check("https://mac.ts.net")
                self.assertNotIn("address", cs.load())
                reached = server
                cs.check("https://Mac.ts.net")
            self.assertEqual(cs.load()["address"], "https://mac.ts.net/")
            self.assertIn("OK: https://mac.ts.net/ reaches this listener", self.printed())

    def test_names_a_failed_secure_connection(self) -> None:
        def blocked(url, timeout):
            raise cs.urllib.error.URLError(cs.ssl.SSLError(1, "[SSL: TLSV1_ALERT_INTERNAL_ERROR] tlsv1 alert internal error"))

        def nobody(url, timeout):
            raise cs.urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))

        with helper.listening() as server, mock.patch.object(cs, "PORT", server.server_port):
            cs.save(listener={"id": server.instance})
            with mock.patch.object(cs.urllib.request, "urlopen", blocked), self.assertRaisesRegex(SystemExit, "(?s)secure connection.*tailscale funnel status"):
                cs.check("https://mac.ts.net")
            with mock.patch.object(cs.urllib.request, "urlopen", nobody), self.assertRaisesRegex(SystemExit, "Nothing answered"):
                cs.check("https://mac.ts.net")


if __name__ == "__main__":
    unittest.main()
