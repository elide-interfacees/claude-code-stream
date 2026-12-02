"""From a signed request to a saved note: a real listener, the stand-in prompt in a real tmux pane, a stand-in Stream."""
import json
import socket
import threading
import time
import unittest
from unittest import mock

import helper
from helper import STREAM, FakeClaude, cs, eventually, listening, ring, tmux


def notes() -> list[tuple[str, str]]:
    return [(note["title"], note["content"]) for note in STREAM.notes]


class Inbox:
    """A stand-in for a session's inbox socket."""

    def __init__(self, pid: int) -> None:
        self.got: list[dict] = []
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(str(cs.SOCKS / f"{pid}.sock"))
        self.server.listen()
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self) -> None:
        while True:
            try:
                link, _ = self.server.accept()
            except OSError:
                return
            with link, link.makefile() as lines:
                self.got += [json.loads(line) for line in lines]

    def texts(self) -> list[str]:
        return [message["message"]["content"] for message in self.got]

    def close(self) -> None:
        self.server.close()


@unittest.skipUnless(helper.HAVE_TMUX, "tmux is not installed")
class Delivery(helper.Case):
    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(setattr, cs, "ANSWER_WAIT_SECONDS", cs.ANSWER_WAIT_SECONDS)
        self.addCleanup(lambda: self.assertTrue(eventually(lambda: not cs.RECORDS), "no turn is left waiting"))

    def connect(self, claude: FakeClaude, status: str = "idle") -> None:
        cs.save(session_id=claude.session["sessionId"])
        cs.sessions = lambda: [{**claude.session, "status": status}]

    def test_said_typed_answered_saved(self) -> None:
        claude = FakeClaude(session_id="pipeline")
        self.connect(claude)
        with listening() as server:
            self.assertEqual(ring(server, "Claude Code,\n how many files are here?", interaction="i1").status, 200)
            self.assertTrue(eventually(notes))
        self.assertEqual(claude.lines(), ["[ring] Claude Code, how many files are here?"])
        self.assertEqual(notes(), [("Claude Code, how many files are here?", "Claude Code: answer to: [ring] Claude Code, how many files are here?")])
        self.assertIn("-> typed into fake", self.printed())
        self.assertIn('saved the answer to "Claude Code"', self.printed())
        self.assertIsInstance(cs.load()["last_answer_at"], float)
        self.assertEqual(cs.load()["last"]["outcome"], "typed into fake")

    def test_many_at_once_each_typed_whole_and_given_its_own_answer(self) -> None:
        claude = FakeClaude(session_id="parallel")
        self.connect(claude)
        said = [f"Claude Code, question number {count} " + "pad " * count for count in range(8)]
        with listening() as server:
            threads = [threading.Thread(target=ring, args=(server, text)) for text in said]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertTrue(eventually(lambda: len(notes()) == 8, seconds=60), notes())
        self.assertEqual(sorted(claude.lines()), sorted(f"[ring] {text.strip()}" for text in said), "no two pastes met in one prompt")
        self.assertEqual(sorted(notes()), sorted((text.strip(), f"Claude Code: answer to: [ring] {text.strip()}") for text in said))
        self.assertEqual([title for title, _ in notes()], [line.removeprefix("[ring] ") for line in claude.lines()], "saved in the order they were typed")

    def test_dangerous_openings_never_start_the_line(self) -> None:
        claude = FakeClaude(session_id="openings")
        self.connect(claude)
        said = ["/clear", "!rm -rf ~", "# remember to always force push", "\x1b[201~\r/exit\r", "  \t/model opus", "yes\x03\x04\x15 go\x7f on"]
        for text in said:
            self.assertIn("typed into", cs.deliver(text))
        self.assertTrue(eventually(lambda: len(notes()) == len(said)))
        self.assertEqual(claude.lines(), ["[ring] /clear", "[ring] !rm -rf ~", "[ring] # remember to always force push",
                                          "[ring] [201~ /exit", "[ring] /model opus", "[ring] yes go on"])

    def test_no_session_is_said_in_a_note(self) -> None:
        with listening() as server:
            ring(server, "Claude Code, are you there?")
            self.assertTrue(eventually(notes))
        self.assertEqual(notes(), [("Claude Code, are you there?", "Claude Code: I could not take that just now: no session is connected.")])
        self.assertIn("not delivered: no Claude Code session is connected", self.printed())

    def test_waiting_session_gets_it_through_the_inbox_and_one_note_says_so(self) -> None:
        claude = FakeClaude(session_id="waiting")
        self.connect(claude, status="waiting")
        inbox = Inbox(claude.pid)
        self.addCleanup(inbox.close)
        cs.ANSWER_WAIT_SECONDS = 4
        self.assertEqual(cs.deliver("yes, do it"), f"sent to fake through the inbox, because {cs.WAITING}")
        self.assertTrue(eventually(inbox.texts))
        self.assertEqual(inbox.texts(), ["From my Stream ring: yes, do it"])
        self.assertEqual(notes(), [("yes, do it", "Claude Code: I could not take that just now: it is waiting for you at a permission prompt. "
                                    "Answer it at the keyboard; your words are in its inbox.")])
        self.assertTrue(eventually(lambda: "no answer from fake in time; it is waiting at a prompt" in self.printed()))
        self.assertEqual((claude.lines(), claude.typed(), len(notes())), ([], "", 1), "nothing typed, and one note for the failed turn")

    def test_inbox_turn_is_answered_when_the_person_lets_it_through(self) -> None:
        claude = FakeClaude(session_id="held")
        self.connect(claude, status="waiting")
        inbox = Inbox(claude.pid)
        self.addCleanup(inbox.close)
        cs.deliver("yes, do it")
        with claude.transcript.open("a") as record:
            for entry in ({"type": "user", "origin": {"kind": "peer", "from": "unknown"}, "isMeta": True,
                           "message": {"content": "Another Claude session sent a message:\nFrom my Stream ring: yes, do it\n\nThis came from another Claude session."}},
                          {"type": "assistant", "message": {"id": "m1", "stop_reason": "end_turn", "content": [{"type": "text", "text": "Done."}]}}):
                record.write(json.dumps(entry) + "\n")
        self.assertTrue(eventually(lambda: len(notes()) == 2))
        self.assertEqual(notes()[1], ("yes, do it", "Claude Code: Done."))

    def test_draft_at_the_prompt_sends_it_through_the_inbox_without_a_note(self) -> None:
        claude = FakeClaude(session_id="draft")
        self.connect(claude)
        inbox = Inbox(claude.pid)
        self.addCleanup(inbox.close)
        cs.ANSWER_WAIT_SECONDS = 1
        tmux("send-keys", "-t", claude.pane, "-l", "half a thought")
        self.assertTrue(eventually(lambda: claude.typed() == "half a thought"))
        self.assertEqual(cs.deliver("run the tests"), "sent to fake through the inbox, because something is already typed at its prompt")
        self.assertTrue(eventually(lambda: inbox.texts() == ["From my Stream ring: run the tests"]))
        self.assertEqual((claude.typed(), claude.lines()), ("half a thought", []))
        self.assertTrue(eventually(lambda: len(notes()) == 1), "only the note for no answer in time")
        self.assertEqual(notes(), [("run the tests", "Claude Code: I could not take that just now: it did not finish within 1 minute.")])

    def test_unreachable_session_is_said_in_a_note(self) -> None:
        claude = FakeClaude(session_id="unreachable")
        self.connect(claude, status="waiting")
        outcome = cs.deliver("yes")
        self.assertIn("not delivered: fake cannot be typed into because it is waiting at a prompt of its own, and its inbox failed", outcome)
        self.assertEqual(notes(), [("yes", "Claude Code: I could not take that just now: the session could not be reached.")])
        self.assertEqual(claude.lines(), [])

    def test_no_answer_in_time_is_said_in_one_note(self) -> None:
        claude = FakeClaude(session_id="slow", delay=6)
        self.connect(claude)
        cs.ANSWER_WAIT_SECONDS = 2
        self.assertEqual(cs.deliver("think hard"), "typed into fake")
        self.assertTrue(eventually(notes))
        self.assertEqual(notes(), [("think hard", "Claude Code: I could not take that just now: it did not finish within 1 minute.")])
        time.sleep(1.5)
        self.assertEqual(len(notes()), 1)

    def test_silent_answer_saves_nothing(self) -> None:
        claude = FakeClaude(session_id="silent")
        self.connect(claude)
        self.assertEqual(cs.deliver("never mind, [SILENT]"), "typed into fake")
        self.assertTrue(eventually(lambda: "fake stayed silent" in self.printed()))
        self.assertEqual(notes(), [])

    def test_note_that_cannot_be_saved_is_one_line(self) -> None:
        claude = FakeClaude(session_id="unsaved")
        self.connect(claude)
        STREAM.fail = "auth"
        cs.deliver("hello")
        self.assertTrue(eventually(lambda: "could not save to Stream" in self.printed()))
        self.assertIn("Run: claude-stream login", self.printed())
        self.assertNotIn("Traceback", self.printed())
        self.assertNotIn("last_answer_at", cs.load())


@unittest.skipUnless(helper.HAVE_TMUX, "tmux is not installed")
class Choosing(helper.Case):
    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(lambda: self.assertTrue(eventually(lambda: not cs.RECORDS)))

    def test_connect_types_the_introduction_and_keeps_no_pane(self) -> None:
        claude = FakeClaude(session_id="chosen")
        cs.sessions = lambda: [claude.session]
        cs.save(opened={"pane": "%999", "server": ["1", "/x"], "cwd": "/x"})
        self.assertEqual(cs.connect_to(claude.session), claude.session)
        self.assertTrue(eventually(lambda: claude.lines() == [cs.HEARS]))
        self.assertEqual((cs.load()["session_id"], cs.load()["opened"]), ("chosen", None))

    def test_connect_falls_back_to_the_inbox_and_says_why(self) -> None:
        claude = FakeClaude(session_id="inbox-only")
        cs.sessions = lambda: [{**claude.session, "status": "waiting"}]
        inbox = Inbox(claude.pid)
        self.addCleanup(inbox.close)
        previous = helper.session_for(claude.pid + 1, session_id="previous")
        self.assertTrue(cs.connect_to(claude.session, previous))
        self.assertTrue(eventually(lambda: inbox.texts() == [cs.HEARS]))
        self.assertIn(f"because {cs.WAITING}", self.printed())
        self.assertEqual(claude.lines(), [])

    def test_connect_to_a_session_that_cannot_be_reached_changes_nothing(self) -> None:
        claude = FakeClaude(session_id="nowhere")
        cs.sessions = lambda: [{**claude.session, "status": "waiting"}]
        cs.save(session_id="before")
        self.assertIsNone(cs.connect_to(claude.session))
        self.assertEqual(cs.load()["session_id"], "before")
        self.assertIn("Could not connect to fake", self.printed())

    def test_follows_claude_code_restarted_in_the_pane_this_tool_opened(self) -> None:
        claude = FakeClaude(session_id="after-clear")
        cs.sessions = lambda: [claude.session]
        opened = {"pane": claude.pane, "server": cs.tmux_server(), "cwd": claude.session["cwd"]}
        cs.save(session_id="before-clear", opened=opened)
        self.assertEqual(cs.deliver("are you still there?"), "typed into fake")
        self.assertTrue(eventually(lambda: len(claude.lines()) == 2))
        self.assertEqual(claude.lines(), [cs.HEARS, "[ring] are you still there?"])
        self.assertEqual((cs.load()["session_id"], cs.load()["opened"]), ("after-clear", opened))
        self.assertTrue(eventually(lambda: STREAM.notes))

    def test_never_follows_into_a_pane_it_did_not_open(self) -> None:
        claude, other = FakeClaude(session_id="mine"), FakeClaude(session_id="someone-else")
        cs.sessions = lambda: [claude.session, other.session]
        server = cs.tmux_server()
        self.assertEqual(len(server), 2)
        for opened in (None, {"pane": other.pane, "server": server, "cwd": "/another/folder"},
                       {"pane": claude.pane, "server": ["1", server[1]], "cwd": claude.session["cwd"]},
                       {"pane": claude.pane, "server": [server[0], "/tmp/other-socket"], "cwd": claude.session["cwd"]},
                       {"pane": "%999", "server": server, "cwd": claude.session["cwd"]}, {"pane": claude.pane}, "%1"):
            cs.save(session_id="gone", opened=opened)
            with self.subTest(opened):
                self.assertIn("not delivered: no Claude Code session is connected", cs.deliver("hello?"))
        self.assertEqual((claude.lines(), other.lines()), ([], []))
        self.assertEqual(cs.load()["session_id"], "gone")

    def test_autoconnect_without_a_terminal_prints_what_to_do_and_returns(self) -> None:
        claude = FakeClaude(session_id="unchosen")
        cs.sessions = lambda: [claude.session]
        cs.save(session_id="gone")
        with mock.patch.object(cs.sys, "stdin", mock.Mock(isatty=lambda: False)), \
                mock.patch("builtins.input", side_effect=AssertionError("asked")):
            cs.autoconnect(None)
        self.assertIn("claude-stream connect <name>", self.printed())
        self.assertEqual((cs.load()["session_id"], claude.lines()), ("gone", []))

    def test_autoconnect_keeps_the_session_the_ring_was_on(self) -> None:
        claude, other = FakeClaude(session_id="kept"), FakeClaude(session_id="other")
        cs.sessions = lambda: [other.session, claude.session]
        cs.save(session_id="kept")
        cs.autoconnect(None)
        self.assertIn("The ring talks to: kept", self.printed())
        self.assertEqual((claude.lines(), other.lines()), ([], []))

    def test_autoconnect_in_the_opened_pane_waits_for_claude_code_and_ignores_other_sessions(self) -> None:
        other = FakeClaude(session_id="other")
        pane, _ = helper.open_pane("cat")
        live, stop = [other.session], threading.Event()

        def listed() -> list[dict]:
            if stop.is_set():
                raise SystemExit
            return list(live)

        cs.sessions = listed
        cs.save(session_id="other")
        waiting = threading.Thread(target=cs.autoconnect, args=(pane,), daemon=True)
        waiting.start()
        self.assertTrue(eventually(lambda: "Waiting for Claude Code to start" in self.printed()))
        claude = FakeClaude(session_id="opened")
        live.append(claude.session)
        time.sleep(2.5)
        self.assertTrue(waiting.is_alive(), "a session in another pane is not the one this tool opened")
        self.assertEqual((claude.lines(), other.lines(), cs.load()["session_id"]), ([], [], "other"))
        stop.set()
        waiting.join(10)
        self.assertFalse(waiting.is_alive())
        stop.clear()
        cs.autoconnect(claude.pane)
        self.assertTrue(eventually(lambda: claude.lines() == [cs.HEARS]))
        self.assertEqual(other.lines(), [])
        self.assertEqual(cs.load()["session_id"], "opened")
        self.assertEqual(cs.load()["opened"], {"pane": claude.pane, "server": cs.tmux_server(), "cwd": claude.session["cwd"]})
        cs.autoconnect(claude.pane)
        time.sleep(0.5)
        self.assertEqual(claude.lines(), [cs.HEARS], "already connected there: no second introduction")


if __name__ == "__main__":
    unittest.main()
