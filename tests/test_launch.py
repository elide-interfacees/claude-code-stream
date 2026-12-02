"""`claude-stream` with no arguments, for real: tmux windows, the listener as its own process, a stand-in `claude`."""
import json
import os
import socket
import sys
import unittest
from unittest import mock

import helper
from helper import STREAM, TEMP, cs, eventually, tmux

counter = iter(range(1000))


@unittest.skipUnless(helper.HAVE_TMUX, "tmux is not installed")
class Launch(helper.Case):
    def setUp(self) -> None:
        super().setUp()
        count = next(counter)
        self.state = TEMP / f"launch-{count}"
        self.work = TEMP / f"my \"proj\" it's {count}"
        self.room = f"ring-my-proj-it-s-{count}"
        tools = self.state / "bin"
        tools.mkdir(parents=True)
        self.work.mkdir()
        self.transcript = cs.PROJECTS / "-launch" / f"launched-{count}.jsonl"
        self.transcript.parent.mkdir(exist_ok=True)
        # `claude agents --json` answers from a file the test writes; anything else is the stand-in prompt.
        (tools / "claude").write_text(
            f'#!/bin/sh\nif [ "$1" = agents ]; then cat "{self.state}/sessions.json" 2>/dev/null || echo "[]"; exit 0; fi\n'
            f'echo $$ > "{self.state}/pid"\nexec "{sys.executable}" "{helper.FAKE_CLAUDE}" "{self.state}/submitted.jsonl" "{self.transcript}"\n')
        (tools / "claude").chmod(0o755)
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        home = TEMP / f"home dir {count}"
        for patch in (mock.patch.dict(os.environ, {"PATH": f"{tools}:{os.environ['PATH']}", "STREAM_RING_TAG": "(my ring)"}),
                      mock.patch.object(cs, "PORT", port), mock.patch.object(cs, "HOME", home), mock.patch.object(cs, "CONFIG", home / "config.json"),
                      mock.patch.object(cs.os, "execvp")):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.work)
        helper.fresh_config()
        cs.sessions = self.listed

    def listed(self) -> list[dict]:
        try:
            return json.loads((self.state / "sessions.json").read_text())
        except OSError:
            return []

    def claude_started(self, session_id: str) -> int:
        """Wait for the stand-in to run, then let `claude agents --json` list it."""
        self.assertTrue(eventually(lambda: (self.state / "pid").exists() and (self.state / "pid").read_text().strip()))
        pid = int((self.state / "pid").read_text())
        (self.state / "sessions.json").write_text(json.dumps([helper.session_for(pid, session_id=session_id)]))
        return pid

    def panes(self, room: str) -> dict[str, str]:
        listed = tmux("list-panes", "-s", "-t", f"={room}", "-F", f"#{{{cs.PANE_MARK}}}\t#{{pane_id}}\t#{{pane_dead}}\t#{{window_name}}")
        return {line.split("\t")[0].split(" ")[0] + ("" if line.split("\t")[2] == "0" else " (dead)"): line.split("\t")[1]
                for line in listed.splitlines() if line.split("\t")[0]}

    def submitted(self) -> list[str]:
        try:
            return [json.loads(line) for line in (self.state / "submitted.jsonl").read_text().splitlines()]
        except OSError:
            return []

    def say(self, text: str) -> None:
        self.assertTrue(eventually(lambda: cs.answering() and cs.answering() == (cs.load().get("listener") or {}).get("id"), seconds=30))
        body = json.dumps({"text": text, "reply": "Sent to Claude Code."}).encode()
        self.assertEqual(helper.post(mock.Mock(server_port=cs.PORT), body).status, 200)

    def test_opens_claude_code_and_the_listener_and_reopens_what_is_missing(self) -> None:
        cs.launch()
        self.addCleanup(tmux, "kill-session", "-t", f"={self.room}")
        cs.os.execvp.assert_called_once_with("tmux", ["tmux", "attach-session", "-t", f"={self.room}"])
        first = self.panes(self.room)
        self.assertEqual(sorted(first), ["claude", "listener"])
        self.assertEqual(tmux("display-message", "-p", "-t", first["claude"], "#{pane_current_path}").strip(), str(self.work.resolve()))

        session_id = self.transcript.stem
        self.claude_started(session_id)
        self.assertTrue(eventually(lambda: cs.load().get("session_id") == session_id, seconds=30), tmux("capture-pane", "-p", "-t", first["listener"]))
        self.assertEqual(cs.load()["opened"]["pane"], first["claude"])
        self.assertTrue(eventually(lambda: len(self.submitted()) == 1))
        self.assertIn("Lines that start with (my ring),", self.submitted()[0], "STREAM_ settings reach the listener, spaces and all")

        self.say("hello there")
        self.assertTrue(eventually(lambda: STREAM.notes, seconds=30), tmux("capture-pane", "-p", "-t", first["listener"]))
        self.assertEqual(self.submitted()[1], "(my ring) hello there")
        self.assertEqual(STREAM.notes[0]["content"], "Claude Code: answer to: (my ring) hello there")

        cs.status()
        for line in (f"listening on 127.0.0.1:{cs.PORT}", "Secret:            saved", '"Claude Code" is set up', "typed at its prompt, like your keyboard",
                     "Last passed on:    just now: typed into fake", "Last answer saved: just now"):
            self.assertIn(line, self.printed())

        cs.launch()
        self.assertEqual(self.panes(self.room), first, "run again: the same two windows")

        tmux("kill-pane", "-t", first["listener"])
        cs.launch()
        second = self.panes(self.room)
        self.assertEqual(second["claude"], first["claude"])
        self.assertNotEqual(second["listener"], first["listener"])
        self.say("still with me?")
        self.assertTrue(eventually(lambda: len(STREAM.notes) == 2, seconds=30), tmux("capture-pane", "-p", "-t", second["listener"]))
        self.assertEqual(len(self.submitted()), 3, "the new listener did not introduce itself to the session again")

        (self.state / "pid").unlink()
        (self.state / "sessions.json").write_text("[]")
        tmux("kill-pane", "-t", second["claude"])
        cs.launch()
        third = self.panes(self.room)
        self.assertEqual(sorted(third), ["claude", "listener"])
        self.assertNotIn(third["claude"], second.values())
        self.assertNotIn(third["listener"], second.values(), "the old listener followed a window that is gone")
        self.claude_started(session_id)
        self.assertTrue(eventually(lambda: (cs.load().get("opened") or {}).get("pane") == third["claude"], seconds=30),
                        tmux("capture-pane", "-p", "-t", third["listener"]))

    def test_listener_that_cannot_start_stays_readable(self) -> None:
        with helper.listening() as taken, mock.patch.object(cs, "PORT", taken.server_port):
            cs.launch()
            self.addCleanup(tmux, "kill-session", "-t", f"={self.room}")
            self.assertTrue(eventually(lambda: "listener (dead)" in self.panes(self.room), seconds=20))
            self.assertIn(f"Cannot listen on 127.0.0.1:{taken.server_port}", tmux("capture-pane", "-p", "-J", "-t", self.panes(self.room)["listener (dead)"]).replace("\n", ""))
        cs.launch()
        self.assertEqual(sorted(self.panes(self.room)), ["claude", "listener"], "a dead listener window is replaced")

    def test_inside_tmux_opens_windows_in_the_session_you_are_in(self) -> None:
        pane, _ = helper.open_pane("cat")
        room, session, server, path = tmux("display-message", "-p", "-t", pane, "#{session_name}\t#{session_id}\t#{pid}\t#{socket_path}").strip().split("\t")
        self.addCleanup(tmux, "kill-session", "-t", f"={room}")
        with mock.patch.dict(os.environ, {"TMUX": f"{path},{server},{session.lstrip('$')}", "TMUX_PANE": pane}):
            cs.launch()
            cs.os.execvp.assert_not_called()
            opened = self.panes(room)
            self.assertEqual(sorted(opened), ["claude", "listener"])
            self.assertEqual(tmux("display-message", "-p", "-t", f"={room}:", "#{pane_id}").strip(), opened["claude"], "Claude Code's window is shown")
            self.assertNotIn(self.room, tmux("list-sessions", "-F", "#{session_name}").split())
            cs.launch()
            self.assertEqual(self.panes(room), opened)

    def test_needs_tmux_and_claude(self) -> None:
        with mock.patch.dict(os.environ, {"PATH": str(self.state)}), self.assertRaisesRegex(SystemExit, "claude-stream start"):
            cs.launch()


if __name__ == "__main__":
    unittest.main()
