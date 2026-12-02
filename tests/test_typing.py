"""The typing safeguards, against real terminals on the tests' own tmux server."""
import subprocess
import sys
import time
import unittest

import helper
from helper import TEMP, FakeClaude, cs, eventually, open_pane, session_for, shown, tmux

RULE = "\x1b[38;5;244m" + "─" * 40 + " my-project ─"
STATUS = "\x1b[39m  \x1b[38;5;220m⏵⏵ auto mode on\x1b[38;5;246m (shift+tab to cycle)\x1b[39m"


def screen(*prompt_rows: str, x: int, above: tuple[str, ...] = ("⏺ Done.", "\x1b[39m", RULE)) -> tuple:
    rows = [*above, *prompt_rows, RULE, STATUS, ""]
    return False, x, len(above) + len(prompt_rows) - 1, rows


class PromptBox(unittest.TestCase):
    """Rows as tmux captured them from Claude Code 2.1.334."""

    def test_empty(self) -> None:
        self.assertEqual(cs.at_prompt(screen("\x1b[39m❯\xa0", x=2)), "")
        self.assertEqual(cs.at_prompt(screen('\x1b[39m❯ \x1b[2mTry "write a test for AppDelegate.swift"\x1b[0m', x=2)), "")

    def test_a_draft(self) -> None:
        self.assertEqual(cs.at_prompt(screen("\x1b[39m❯ abc def", x=9)), "abc def")
        self.assertEqual(cs.at_prompt(screen("\x1b[39m❯ abc def", x=2)), "abc def", "caret moved to the start")
        self.assertEqual(cs.at_prompt(screen("\x1b[39m❯ git push \x1b[2m--force\x1b[0m", x=11)), "git push ", "a dim suggestion after typed words")

    def test_a_draft_over_several_rows(self) -> None:
        self.assertEqual(cs.at_prompt(screen("\x1b[39m❯ [ring] word0 word1", "  word2 word3", "  word4", x=7)), "[ring] word0 word1\nword2 word3\nword4")
        self.assertEqual(cs.at_prompt(screen("\x1b[39m❯ first line", "", x=2)), "first line\n", "a draft that ends with a new line")

    def test_not_a_prompt_box(self) -> None:
        trust = ["", "\x1b[38;5;220m" + "─" * 60, "\x1b[39m \x1b[1m\x1b[38;5;220mAccessing\x1b[0m \x1b[1m\x1b[38;5;220mworkspace:\x1b[0m", "",
                 " \x1b[1m/Users/me/project\x1b[0m", "", " Quick safety check: Is this a project you created or one you trust?", "",
                 " \x1b[38;5;246m\x1b]8;id=zaxmda;https://code.claude.com/docs/en/security\x1b\\Security guide\x1b[39m\x1b]8;;\x1b\\", "",
                 " \x1b[38;5;153m❯\x1b[39m \x1b[38;5;153mNo,\x1b[39m \x1b[38;5;153mexit\x1b[39m", "   Yes, I trust this folder", "",
                 " \x1b[38;5;246mEnter\x1b[39m \x1b[38;5;246mto\x1b[39m confirm", ""]
        self.assertIsNone(cs.at_prompt((False, 1, 10, trust)), "the folder-trust question")
        menu = ["⏺ Bash(rm -rf build)", RULE, "\x1b[39m Do you want to proceed?", " ❯ 1. Yes", "   2. No", RULE, ""]
        self.assertIsNone(cs.at_prompt((False, 1, 3, menu)), "a permission question")
        self.assertIsNone(cs.at_prompt((False, 2, 3, ["⏺ Done.", RULE, "\x1b[39m!\xa0ls", RULE, ""])), "shell mode")
        self.assertIsNone(cs.at_prompt((False, 2, 2, ["⏺ Done.", "", "\x1b[39m❯ [ring] an earlier prompt, shown in the conversation", "⏺ Its answer", ""])))
        self.assertIsNone(cs.at_prompt((False, 2, 0, ["❯ ", RULE, ""])), "no rule above")
        self.assertIsNone(cs.at_prompt((False, 2, 2, ["x", RULE, "❯ "])), "no rule below")
        self.assertIsNone(cs.at_prompt((False, 2, 3, ["x", RULE, "❯ abc", "not a continuation", RULE, ""])))
        self.assertIsNone(cs.at_prompt((False, 5, 1, ["$ vim notes.txt", "~ ❯ ", "~", ""])), "another program")
        self.assertIsNone(cs.at_prompt((False, 0, 99, ["x", RULE, "❯ ", RULE])), "cursor off the screen")
        self.assertIsNone(cs.at_prompt((False, 0, 0, [])))

    def test_dim_text_is_not_typed_text(self) -> None:
        for row, expected in (
            ("plain", "plain"), ("\x1b[2mdim\x1b[0m", ""), ("\x1b[2mdim\x1b[22mplain", "plain"), ("\x1b[2mdim\x1b[mplain", "plain"),
            ("\x1b[2m\x1b[38;5;246mdim in a colour\x1b[39m still dim\x1b[0m", ""), ("\x1b[38;5;2mcolour two is not dim", "colour two is not dim"),
            ("\x1b[38;2;2;2;2mnor is this\x1b[48;5;22m", "nor is this"), ("\x1b[1;2mbold and dim\x1b[0;1mbold", "bold"),
            ("\x1b[0;2mreset then dim", ""), ("a\x1b[2mb\x1b[0mc\x1b[2md", "ac"), ("\x1b]8;;https://x\x1b\\link\x1b]8;;\x1b\\", "link"),
            ("❯\xa0", "❯ "),
        ):
            with self.subTest(row):
                self.assertEqual(cs.visible(row), expected)


@unittest.skipUnless(helper.HAVE_TMUX, "tmux is not installed")
class Typing(helper.Case):
    def use(self, *listed: dict) -> None:
        """What a fresh `claude agents --json` would say, one answer per call; the last one repeats."""
        answers = list(listed)
        cs.sessions = lambda: [answers.pop(0) if len(answers) > 1 else answers[0]]

    def test_types_into_an_empty_prompt_and_submits_once(self) -> None:
        claude = FakeClaude()
        self.use(claude.session)
        self.assertEqual(claude.typed(), "", "the dim placeholder is not a draft")
        self.assertIsNone(cs.type_into(claude.session, "[ring] run the tests"))
        self.assertTrue(eventually(claude.lines))
        self.assertEqual(claude.lines(), ["[ring] run the tests"])
        self.assertEqual(claude.typed(), "")

    def test_a_busy_session_is_typed_into_as_well(self) -> None:
        claude = FakeClaude()
        self.use({**claude.session, "status": "busy"})
        self.assertIsNone(cs.type_into(claude.session, "[ring] and one more thing"))
        self.assertTrue(eventually(lambda: claude.lines() == ["[ring] and one more thing"]))

    def test_words_arrive_exactly_as_one_line(self) -> None:
        claude = FakeClaude(width=60)
        self.use(claude.session)
        hard = ["[ring] it's \"quoted\" $(touch x) `id` ; rm -rf ~ && echo \\n | cat > f <in> 100% ~user #tag !bang é 日本語 😀",
                "[ring] " + " ".join(f"word{count}" for count in range(60)),
                "[ring] " + " ".join(f"word{count}" for count in range(260))]
        for line in hard:
            self.assertIsNone(cs.type_into(claude.session, line), line[:40])
        self.assertTrue(eventually(lambda: len(claude.lines()) == 3))
        self.assertEqual(claude.lines(), hard)
        self.assertGreater(len(hard[2]), 800, "long enough for Claude Code to show the paste as a marker")
        self.assertFalse((TEMP / "x").exists())

    def test_refuses_every_status_but_idle_and_busy(self) -> None:
        claude = FakeClaude()
        before = shown(claude.pane)
        for status, why in (("waiting", cs.WAITING), ("shell", "its status is shell"), ("starting", "its status is starting"), (None, "its status is None")):
            self.use({**claude.session, "status": status})
            with self.subTest(status):
                self.assertEqual(cs.type_into(claude.session, "[ring] yes"), why)
        cs.sessions = lambda: []
        self.assertEqual(cs.type_into(claude.session, "[ring] yes"), "its status is gone")
        self.use({**claude.session, "pid": claude.pid + 1})
        self.assertEqual(cs.type_into(claude.session, "[ring] yes"), "its status is gone", "the same id on another process is another session")
        self.assertEqual(shown(claude.pane), before)
        self.assertEqual(claude.lines(), [])

    def test_refuses_a_half_typed_line_and_leaves_it_alone(self) -> None:
        claude = FakeClaude()
        self.use(claude.session)
        tmux("send-keys", "-t", claude.pane, "-l", "git push --for")
        self.assertTrue(eventually(lambda: claude.typed() == "git push --for"))
        self.assertEqual(cs.type_into(claude.session, "[ring] yes"), "something is already typed at its prompt")
        time.sleep(0.5)
        self.assertEqual(claude.typed(), "git push --for")
        self.assertEqual(claude.lines(), [])
        tmux("send-keys", "-t", claude.pane, "C-u")
        self.assertTrue(eventually(lambda: claude.typed() == ""))
        self.assertIsNone(cs.type_into(claude.session, "[ring] yes"))
        self.assertTrue(eventually(lambda: claude.lines() == ["[ring] yes"]))

    def test_refuses_a_pane_in_copy_mode(self) -> None:
        claude = FakeClaude()
        self.use(claude.session)
        tmux("copy-mode", "-t", claude.pane)
        self.assertEqual(cs.type_into(claude.session, "[ring] yes"), "its tmux pane is in copy mode")
        time.sleep(0.5)
        self.assertEqual(tmux("display-message", "-p", "-t", claude.pane, "#{pane_in_mode}").strip(), "1")
        tmux("send-keys", "-t", claude.pane, "-X", "cancel")
        self.assertEqual((claude.typed(), claude.lines()), ("", []))
        self.assertIsNone(cs.type_into(claude.session, "[ring] yes"))
        self.assertTrue(eventually(lambda: claude.lines() == ["[ring] yes"]))

    def test_takes_back_the_paste_when_the_session_starts_waiting(self) -> None:
        claude = FakeClaude(width=50)
        self.use(claude.session, {**claude.session, "status": "waiting"})
        line = "[ring] yes " + "and more words " * 12
        self.assertEqual(cs.type_into(claude.session, line), cs.WAITING)
        self.assertTrue(eventually(lambda: claude.typed() == ""), claude.typed())
        time.sleep(0.5)
        self.assertEqual(claude.lines(), [], "Enter was never pressed")

    def test_takes_back_the_paste_when_other_keys_got_in_first(self) -> None:
        claude = FakeClaude()
        self.use(claude.session)
        real = cs.tmux

        def with_a_keystroke_in_between(*arguments, text=None):
            if arguments[0] == "paste-buffer":
                tmux("send-keys", "-t", claude.pane, "-l", "y")
            return real(*arguments, text=text)

        cs.tmux = with_a_keystroke_in_between
        self.addCleanup(setattr, cs, "tmux", real)
        self.assertEqual(cs.type_into(claude.session, "[ring] delete the branch"), "the words did not appear at its prompt as sent")
        self.assertTrue(eventually(lambda: claude.typed() == ""))
        time.sleep(0.5)
        self.assertEqual(claude.lines(), [])

    def test_each_paste_has_its_own_buffer_and_leaves_none_behind(self) -> None:
        claude = FakeClaude()
        self.use(claude.session)
        real, used = cs.tmux, []

        def noting(*arguments, text=None):
            if arguments[0] == "load-buffer":
                used.append(arguments[2])
            return real(*arguments, text=text)

        cs.tmux = noting
        self.addCleanup(setattr, cs, "tmux", real)
        for count in range(3):
            self.assertIsNone(cs.type_into(claude.session, f"[ring] {count}"))
        self.assertEqual(len(set(used)), 3)
        self.assertNotIn("claude-stream", subprocess.run(["tmux", "list-buffers"], capture_output=True, text=True).stdout)

    def test_never_types_into_cat(self) -> None:
        pane, pid = open_pane("cat")
        self.use(session_for(pid))
        before = shown(pane)
        self.assertEqual(cs.type_into(session_for(pid), "[ring] hello"), "its prompt is not where the cursor is")
        time.sleep(0.5)
        self.assertEqual(shown(pane), before)
        self.assertEqual(before.strip(), "")

    def test_never_types_into_a_shell(self) -> None:
        marker = TEMP / "typed-into-a-shell"
        pane, pid = open_pane("env", "PS1=$ ", "ENV=", "/bin/sh")
        self.assertTrue(eventually(lambda: "$" in shown(pane)))
        self.use(session_for(pid))
        before = shown(pane)
        for line in (f"touch {marker}", f"[ring] ; touch {marker}", "❯ "):
            self.assertEqual(cs.type_into(session_for(pid), line), "its prompt is not where the cursor is")
        time.sleep(0.5)
        self.assertEqual(shown(pane), before)
        self.assertFalse(marker.exists())

    def test_never_types_when_the_session_is_not_in_front(self) -> None:
        pane, shell = open_pane("env", "PS1=$ ", "ENV=", "/bin/sh")
        self.assertTrue(eventually(lambda: "$" in shown(pane)))
        submitted = TEMP / "front-submitted.jsonl"
        submitted.write_text("")
        tmux("send-keys", "-t", pane, f"{sys.executable} {helper.FAKE_CLAUDE} {submitted} /dev/null", "Enter")
        self.assertTrue(eventually(lambda: cs.at_prompt(cs.screen(pane)) == ""), "a perfect empty prompt is on screen")
        self.use(session_for(shell))
        self.assertEqual(cs.terminal(session_for(shell)), (pane, False))
        self.assertEqual(cs.type_into(session_for(shell), "[ring] yes"), "another program is in front of it in that pane")
        time.sleep(0.5)
        self.assertEqual((cs.at_prompt(cs.screen(pane)), submitted.read_text()), ("", ""))

    def test_never_types_into_a_session_outside_this_tmux_server(self) -> None:
        elsewhere = subprocess.Popen(["sleep", "60"])
        self.addCleanup(elsewhere.wait)
        self.addCleanup(elsewhere.kill)
        self.use(session_for(elsewhere.pid))
        self.assertEqual(cs.terminal(session_for(elsewhere.pid))[0], None)
        self.assertEqual(cs.type_into(session_for(elsewhere.pid), "[ring] yes"), "it is not in a tmux pane this tool can reach")

    def test_finds_the_pane_by_terminal_and_only_that_one(self) -> None:
        first, second = FakeClaude(session_id="one"), FakeClaude(session_id="two")
        self.assertEqual(cs.terminal(first.session), (first.pane, True))
        self.assertEqual(cs.terminal(second.session), (second.pane, True))
        live = [first.session, second.session]
        self.assertEqual(cs.in_pane(live, second.pane), [second.session])
        self.use(second.session)
        self.assertIsNone(cs.type_into(second.session, "[ring] for two"))
        self.assertTrue(eventually(lambda: second.lines() == ["[ring] for two"]))
        self.assertEqual(first.lines(), [])


if __name__ == "__main__":
    unittest.main()
