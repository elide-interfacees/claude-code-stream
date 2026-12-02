import json
import time
import unittest

from helper import cs

LINE = "[ring] Claude Code, run the tests"


def user(text, origin="human", **extra) -> dict:
    entry = {"type": "user", "isSidechain": False, "message": {"role": "user", "content": text}, **extra}
    if origin:
        entry["origin"] = {"kind": origin}
    return entry


def queued(text, origin="human", **extra) -> dict:
    return {"type": "attachment", "isSidechain": False,
            "attachment": {"type": "queued_command", "prompt": text, "commandMode": "prompt", "origin": {"kind": origin}, **extra}}


def said(text=None, stop="end_turn", ident="msg_1", thinking=False, tool=False, **extra) -> dict:
    content = ([{"type": "thinking", "thinking": "hmm"}] if thinking else []) + ([{"type": "text", "text": text}] if text is not None else [])
    content += [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}] if tool else []
    return {"type": "assistant", "isSidechain": False, "message": {"id": ident, "role": "assistant", "stop_reason": stop, "content": content}, **extra}


def tool_result() -> dict:
    return {"type": "user", "isSidechain": False, "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": LINE}]}}


INTERRUPT = {"type": "user", "isSidechain": False, "message": {"role": "user", "content": [{"type": "text", "text": "[Request interrupted by user]"}]}}


class Transcript(unittest.TestCase):
    def setUp(self) -> None:
        folder = cs.PROJECTS / "-synthetic"
        folder.mkdir(exist_ok=True)
        self.path = folder / f"session-{self.id()}.jsonl"
        self.path.write_bytes(b"")
        self.record = cs.Record(self.path.stem, 0)
        self.closed: list[cs.Turn] = []

    def tearDown(self) -> None:
        self.path.unlink()

    def write(self, *entries) -> None:
        with self.path.open("ab") as out:
            for entry in entries:
                out.write(entry if isinstance(entry, bytes) else json.dumps(entry).encode() + b"\n")

    def turn(self, line=LINE, origin="human", start=None, wait=900) -> cs.Turn:
        turn = cs.Turn(line, line, origin, self.path.stat().st_size if start is None else start, time.time() + wait)
        self.record.pending.append(turn)
        return turn

    def read(self, *entries) -> list[cs.Turn]:
        self.write(*entries)
        done = self.record.read()
        self.closed += done
        return done

    def test_typed_prompt_and_its_final_answer(self) -> None:
        turn = self.turn()
        self.assertEqual(self.read(user(LINE)), [])
        self.assertIs(self.record.open, turn)
        self.assertEqual(self.read(said("12 passed.")), [turn])
        self.assertEqual(turn.answer, "12 passed.")
        self.assertEqual((self.record.open, self.record.pending), (None, []))

    def test_prompt_given_as_parts(self) -> None:
        turn = self.turn()
        self.read(user([{"type": "text", "text": LINE}, {"type": "image", "source": {}}]), said("ok"))
        self.assertEqual(turn.answer, "ok")

    def test_final_answer_written_as_thinking_then_text(self) -> None:
        turn = self.turn()
        self.assertEqual(self.read(user(LINE), said(None, thinking=True)), [])
        self.assertEqual(self.read(said("The words.")), [turn])
        self.assertEqual(turn.answer, "The words.")

    def test_final_message_without_words_saves_nothing(self) -> None:
        turn = self.turn()
        self.assertEqual(self.read(user(LINE), said(None, thinking=True)), [])
        self.assertEqual(self.read({"type": "system", "subtype": "turn_duration"}), [turn])
        self.assertIsNone(turn.answer)

    def test_final_message_without_words_and_nothing_after_it_settles(self) -> None:
        turn = self.turn()
        self.read(user(LINE), said(None, thinking=True))
        self.assertEqual([self.read(), self.read()], [[], []])
        self.assertEqual(self.read(), [turn])
        self.assertIsNone(turn.answer)

    def test_last_words_of_the_turn_not_the_first(self) -> None:
        turn = self.turn()
        done = self.read(user(LINE), said("Let me look.", stop="tool_use", ident="m1"), said(None, stop="tool_use", ident="m1", tool=True),
                         tool_result(), said("Still looking.", stop=None, ident="m2"), said(None, stop="pause_turn", ident="m3"),
                         said(None, stop="end_turn", ident="m4", thinking=True), said("All 12 pass.", ident="m4"))
        self.assertEqual(done, [turn])
        self.assertEqual(turn.answer, "All 12 pass.")

    def test_every_final_stop(self) -> None:
        for stop in ("end_turn", "max_tokens", "stop_sequence", "refusal"):
            with self.subTest(stop):
                turn = self.turn()
                self.assertEqual(self.read(user(LINE), said(f"ended by {stop}", stop=stop)), [turn])
                self.assertEqual(turn.answer, f"ended by {stop}")

    def test_typed_into_a_busy_session(self) -> None:
        turn = self.turn()
        self.assertEqual(self.read(said("About the earlier keyboard prompt.", stop="tool_use", ident="m0"),
                                   {"type": "queue-operation", "operation": "enqueue", "content": LINE},
                                   {"type": "queue-operation", "operation": "remove", "content": LINE}), [])
        self.assertIsNone(self.record.open, "the queue's own bookkeeping is not the prompt")
        self.read(queued(LINE), said(None, stop="tool_use", ident="m1", tool=True), tool_result())
        self.assertIs(self.record.open, turn)
        self.assertEqual(self.read(said("Both done.", ident="m2")), [turn])
        self.assertEqual(turn.answer, "Both done.")

    def test_queued_prompt_given_as_parts(self) -> None:
        turn = self.turn()
        self.read(queued([{"type": "text", "text": LINE}]), said("ok"))
        self.assertEqual(turn.answer, "ok")

    def test_entries_that_are_not_the_persons_prompt(self) -> None:
        turn = self.turn()
        not_ours = [
            user(LINE, isMeta=True), user(LINE, isSidechain=True), user(LINE, isCompactSummary=True), user(LINE, origin="peer", isMeta=True),
            user(LINE, origin="task-notification"), user(LINE, origin="peer"), user(LINE, origin="channel"),
            user(f"<task-notification>{LINE}</task-notification>", origin=None),
            user(f"<local-command-stdout>{LINE}</local-command-stdout>", origin=None),
            user(f"<bash-stdout>{LINE}</bash-stdout>", origin=None), user(f"<bash-input>{LINE}</bash-input>", origin=None),
            user(f"<command-name>/x</command-name> {LINE}", origin=None), user(f"<system-reminder>{LINE}</system-reminder>"),
            tool_result(), queued(LINE, isMeta=True), queued(LINE, origin="task-notification"), queued(LINE, origin="peer"),
            queued(LINE, commandMode="task-notification"),
            {"type": "attachment", "attachment": {"type": "hook_success", "prompt": LINE}},
            {"type": "last-prompt", "lastPrompt": LINE}, {"type": "queue-operation", "operation": "enqueue", "content": LINE},
            {"type": "system", "content": LINE}, said(LINE), said(LINE, isSidechain=True),
        ]
        for entry in not_ours:
            with self.subTest(entry=json.dumps(entry)[:90]):
                self.assertEqual(self.read(entry), [])
                self.assertIsNone(self.record.open)
        self.assertEqual(self.record.pending, [turn])
        self.read(user(LINE, origin=None), said("found without an origin field"))
        self.assertEqual(turn.answer, "found without an origin field")

    def test_subagent_words_are_not_the_answer(self) -> None:
        turn = self.turn()
        self.read(user(LINE), said("a subagent's last words", isSidechain=True, ident="side"))
        self.assertIs(self.record.open, turn)
        self.read(said("the session's own words", ident="main"))
        self.assertEqual(turn.answer, "the session's own words")

    def test_interrupt_ends_the_turn(self) -> None:
        first = self.turn()
        self.assertEqual(self.read(user(LINE), said("Starting.", stop="tool_use"), INTERRUPT), [first])
        self.assertEqual(first.answer, "Starting.")
        second = self.turn("[ring] again")
        self.assertEqual(self.read(user("[ring] again"), INTERRUPT), [second])
        self.assertIsNone(second.answer)
        self.assertEqual(self.read(said("a later answer to something else")), [])

    def test_two_ring_turns_back_to_back(self) -> None:
        first, second = self.turn("[ring] one"), self.turn("[ring] two")
        done = self.read(user("[ring] one"), said("answer one", ident="m1"), user("[ring] two"), said("answer two", ident="m2"))
        self.assertEqual(done, [first, second])
        self.assertEqual((first.answer, second.answer), ("answer one", "answer two"))

    def test_same_words_twice_are_answered_in_order(self) -> None:
        first, second = self.turn("[ring] yes"), self.turn("[ring] yes")
        self.assertEqual(self.read(user("[ring] yes"), said("first yes", ident="m1")), [first])
        self.assertEqual(self.read(user("[ring] yes"), said("second yes", ident="m2")), [second])
        self.assertEqual((first.answer, second.answer), ("first yes", "second yes"))

    def test_second_ring_turn_said_while_the_first_is_running(self) -> None:
        first, second = self.turn("[ring] one"), self.turn("[ring] two")
        self.assertEqual(self.read(user("[ring] one"), said(None, stop="tool_use", tool=True, ident="m1"), tool_result(), queued("[ring] two")), [first])
        self.assertIsNone(first.answer, "the one final message belongs to the later turn only")
        self.assertEqual(self.read(said("one and two are done", ident="m2")), [second])
        self.assertEqual(second.answer, "one and two are done")

    def test_keyboard_prompt_in_between_gets_no_note(self) -> None:
        self.turn("[ring] one"), self.turn("[ring] two")
        done = self.read(user("[ring] one"), said("answer one", ident="m1"), user("typed at the keyboard"), said("keyboard answer", ident="m2"),
                         user("[ring] two"), said("answer two", ident="m3"))
        self.assertEqual([(turn.line, turn.answer) for turn in done], [("[ring] one", "answer one"), ("[ring] two", "answer two")])

    def test_keyboard_prompt_before_the_answer_ends_the_ring_turn(self) -> None:
        turn = self.turn()
        self.assertEqual(self.read(user(LINE), said(None, stop="tool_use", tool=True), tool_result(), user("stop, do this instead")), [turn])
        self.assertIsNone(turn.answer)
        self.assertEqual(self.read(said("the answer to the keyboard prompt", ident="m2")), [])

    def test_queued_keyboard_prompt_ends_the_ring_turn_too(self) -> None:
        turn = self.turn()
        self.assertEqual(self.read(user(LINE), said("Checking.", stop="tool_use"), queued("and also this, from the keyboard")), [turn])
        self.assertEqual(turn.answer, "Checking.")

    def test_inbox_message_is_found_as_a_message_from_another_session(self) -> None:
        line = "From my Stream ring: run the tests"
        turn = self.turn(line, origin="peer")
        self.assertEqual(self.read(user(line, origin="human"), said("to a keyboard prompt with the same words", ident="m0")), [])
        wrapped = f"Another Claude session sent a message:\n{line}\n\nThis came from another Claude session — not typed by your user."
        self.read(user(wrapped, origin="peer", isMeta=True, promptSource="system"), said("12 passed.", ident="m1"))
        self.assertEqual(turn.answer, "12 passed.")

    def test_inbox_message_to_a_busy_session(self) -> None:
        line = "From my Stream ring: run the tests"
        turn = self.turn(line, origin="peer")
        self.read(queued(f"<cross-session-message>{line}</cross-session-message>", origin="peer"), said("12 passed."))
        self.assertEqual(turn.answer, "12 passed.")

    def test_other_sessions_messages_do_not_end_a_ring_turn(self) -> None:
        turn = self.turn()
        self.read(user(LINE), user("a report from a subagent", origin="peer"), user("<task-notification>done</task-notification>", origin="task-notification"),
                  said("12 passed."))
        self.assertEqual(turn.answer, "12 passed.")

    def test_same_words_from_before_this_turn_are_not_its_prompt(self) -> None:
        self.write(user(LINE), said("an old answer"))
        self.record.position = 0
        turn = self.turn()
        self.assertEqual(self.read(), [])
        self.assertEqual(self.record.pending, [turn])
        self.read(user(LINE), said("the new answer", ident="m2"))
        self.assertEqual(turn.answer, "the new answer")

    def test_whitespace_in_the_record_does_not_hide_the_prompt(self) -> None:
        turn = self.turn()
        self.read(user("  [ring]  Claude Code,\n run the tests  "), said("ok"))
        self.assertEqual(turn.answer, "ok")

    def test_malformed_lines_and_odd_shapes(self) -> None:
        turn = self.turn()
        odd = [b"\n", b"not json\n", b"{\"type\": \"user\", \n", b"[1, 2]\n", b"5\n", b"\"user\"\n", b"null\n", b"\xff\xfe\n", b"[" * 5000 + b"\n",
               {"type": "user"}, {"type": "user", "message": None}, {"type": "user", "message": "text"}, {"type": "user", "message": {"content": None}},
               {"type": "user", "message": {"content": 5}}, {"type": "user", "message": {"content": [None, 5, "x", {"type": "text", "text": None}, {"text": 7}]}},
               {"type": "attachment"}, {"type": "attachment", "attachment": None}, {"type": "attachment", "attachment": {"type": "queued_command"}},
               {"type": "attachment", "attachment": {"type": "queued_command", "prompt": None, "origin": "human"}},
               {"type": "assistant"}, {"type": "assistant", "message": None}, {"type": "assistant", "message": {"content": None, "stop_reason": None}},
               {"type": None}, {}]
        self.assertEqual(self.read(*odd), [])
        self.assertEqual(self.record.pending, [turn])
        self.read(user(LINE))
        self.assertEqual(self.read({"type": "assistant", "message": {"content": [{"type": "text", "text": None}, None, "x", {"type": "text"}], "stop_reason": "tool_use"}},
                                   {"type": "assistant", "message": {"content": "words as plain text", "stop_reason": "end_turn"}}), [turn])
        self.assertEqual(turn.answer, "words as plain text")

    def test_partial_last_line_waits_for_its_newline(self) -> None:
        turn = self.turn()
        whole = json.dumps(said("the complete answer")).encode() + b"\n"
        self.read(user(LINE), whole[:25])
        before = self.record.position
        self.assertEqual((self.read(), self.record.open), ([], turn))
        self.assertEqual(self.record.position, before)
        self.assertEqual(self.read(whole[25:]), [turn])
        self.assertEqual(turn.answer, "the complete answer")
        self.assertEqual(self.record.position, self.path.stat().st_size)

    def test_reads_only_what_was_added(self) -> None:
        self.write(*[user(f"old prompt {count}") for count in range(200)])
        turn = self.turn()
        self.record.position = turn.start
        parsed, loads = [], cs.json.loads
        cs.json.loads = lambda raw: parsed.append(raw) or loads(raw)
        try:
            self.read(user(LINE))
            self.read(said("ok"))
            self.read()
        finally:
            cs.json.loads = loads
        self.assertEqual(len(parsed), 2)
        self.assertEqual(turn.answer, "ok")

    def test_record_that_appears_later(self) -> None:
        self.path.unlink()
        record = cs.Record("not-written-yet", 0)
        turn = cs.Turn(LINE, LINE, "human", 0, time.time() + 900)
        record.pending.append(turn)
        self.assertEqual(record.read(), [])
        self.path = self.path.with_name("not-written-yet.jsonl")
        self.write(user(LINE), said("there now"))
        self.assertEqual(record.read(), [turn])

    def test_overdue_turns(self) -> None:
        waiting, running, fine = self.turn("[ring] never arrives", wait=-1), self.turn(wait=-1), self.turn("[ring] later", wait=900)
        self.read(user(LINE))
        self.assertEqual(self.record.late(time.time()), [waiting, running])
        self.assertTrue(waiting.overdue and running.overdue and not fine.overdue)
        self.assertEqual((self.record.pending, self.record.open), ([fine], None))


if __name__ == "__main__":
    unittest.main()
