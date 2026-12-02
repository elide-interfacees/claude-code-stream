import hashlib
import hmac
import http.client
import json
import socket
import time
import unittest

import helper
from helper import SECRET, cs, eventually, listening, post, ring, signature


class Signature(unittest.TestCase):
    body = b'{"text":"hi"}'
    now = 1_800_000_000

    def mac(self, stamp: object, body: bytes | None = None, secret: str = SECRET) -> str:
        return hmac.new(secret.encode(), f"{stamp}.".encode() + (self.body if body is None else body), hashlib.sha256).hexdigest()

    def test_table(self) -> None:
        good, t = self.mac(self.now), self.now
        cases = [
            (f"t={t},v1={good}", True, "as Stream sends it"),
            (f"t={t}, v1={good}", True, "a space after the comma"),
            (f" t = {t} , v1 = {good} ", True, "spaces everywhere"),
            (f"v1={good},t={t}", True, "other order"),
            (f"t={t},v1={'0' * 64},v1={good}", True, "any matching v1"),
            (f"t={t},v0=x,v1={good},extra", True, "unknown parts ignored"),
            (f"t={t - 300},v1={self.mac(t - 300)}", True, "300 s old"),
            (f"t={t + 300},v1={self.mac(t + 300)}", True, "300 s ahead"),
            (f"t={t - 301},v1={self.mac(t - 301)}", False, "301 s old"),
            (f"t={t + 301},v1={self.mac(t + 301)}", False, "301 s ahead"),
            (f"t={t},v1={good.upper()}", False, "upper-case hex"),
            (f"t={t},v1={good[:-1]}", False, "one character short"),
            (f"t={t},v1={self.mac(t, secret='swh_other')}", False, "another secret"),
            (f"t={t},v1={self.mac(t, body=b'{}')}", False, "another body"),
            (f"t={t}", False, "no v1"),
            (f"v1={good}", False, "no timestamp"),
            (f"t=,v1={good}", False, "empty timestamp"),
            (f"t=-{t},v1={self.mac(-t)}", False, "negative timestamp"),
            (f"t=+{t},v1={self.mac(t)}", False, "signed timestamp"),
            (f"t={t}.0,v1={self.mac(t)}", False, "decimal timestamp"),
            ("t=１８０００００００0,v1=" + good, False, "digits that are not ASCII"),
            (f"t={'9' * 5000},v1={good}", False, "an absurd timestamp"),
            (f"t={t},v1=é{good}", False, "non-ASCII in the hex"),
            ("", False, "empty"),
            (",,,=,", False, "noise"),
            (good, False, "just the hex"),
        ]
        for header, expected, why in cases:
            with self.subTest(why):
                self.assertIs(cs.signed_by_stream(SECRET.encode(), header, self.body, now=self.now), expected)

    def test_checks_the_clock_when_no_time_is_given(self) -> None:
        self.assertTrue(cs.signed_by_stream(SECRET.encode(), signature(self.body), self.body))
        self.assertFalse(cs.signed_by_stream(SECRET.encode(), signature(self.body, at=time.time() - 3600), self.body))


class Forwarded(unittest.TestCase):
    def test_stream_said_it_forwarded(self) -> None:
        for said in ("Sent to Claude Code.", "sent to claude code", "SENT TO CLAUDE CODE!", "Sent to  Claude   Code. ",
                     "<AI>Sent to Claude Code.</AI>", "<ai> Sent to Claude Code. </ai>", '"Sent to Claude Code."',
                     "  “Sent to Claude Code.”  ", "… Sent to Claude Code.", "Sent to Claude Code"):
            with self.subTest(said):
                self.assertTrue(cs.forwarded(said))

    def test_anything_else_is_not_forwarding(self) -> None:
        for said in (
            "", " ", "Sent to", "Sent to .",
            "Not sent to Claude Code.", "I have not sent to Claude Code.", "Couldn't be sent to Claude Code.",
            "Never sent to Claude Code.", "It wasn't sent to Claude Code.",
            "OK, I've sent that to Claude Code.", "I sent it to Claude Code.", "Earlier I said: Sent to Claude Code.",
            "You asked what I said. I said Sent to Claude Code.", "Sent to Claude Code. Anything else?",
            "Sent to Claude Code, and I saved a note.", "Sent to Claude Code.\nAlso added a reminder.",
            "Sent to Claude Codex.", "Sent to Claude Code Review.", "Sent to Claude.", "Sent to Code.",
            "Sent to Hermes.", "Sent to Claude Code and Hermes.", 'Sent to "Claude Code".',
            "Enviado a Claude Code.", "Claude Code に送信しました。", "An Claude Code gesendet.", "Envoyé à Claude Code.",
            "<AI>Saved to your notes.</AI>", "<AI>Sent to Claude Code.</AI> <AI>Sent to Hermes.</AI>",
            "Saved a note: sent to Claude Code.", "Reminder set: tell Sam it was sent to Claude Code.",
        ):
            with self.subTest(said):
                self.assertFalse(cs.forwarded(said))

    def test_folder_names_with_punctuation(self) -> None:
        before = cs.FOLDER
        try:
            for folder, said, expected in (
                ("R&D Bot", "Sent to R&D Bot.", True), ("R&D Bot", "Sent to R&D.", False), ("C++", "Sent to C++.", True),
                ("C++", "Sent to C.", False), ("Claude (work)", "Sent to Claude (work).", True),
                ("Claude (work)", "Sent to Claude.", False), ("Código", "sent to CÓDIGO!", True),
            ):
                cs.FOLDER = folder
                with self.subTest(folder=folder, said=said):
                    self.assertIsNone(cs.settings_problem())
                    self.assertIs(cs.forwarded(said), expected)
        finally:
            cs.FOLDER = before

    def test_refuses_folder_names_stream_cannot_echo(self) -> None:
        before = cs.FOLDER
        try:
            for folder in ("Mr. Code", "Claude, Code", "Claude: Code", "...", "!!!", "", "x" * 31):
                cs.FOLDER = folder
                with self.subTest(folder):
                    self.assertIn("STREAM_FOLDER", cs.settings_problem() or "")
            cs.FOLDER = "x" * 30
            self.assertIsNone(cs.settings_problem())
        finally:
            cs.FOLDER = before


class Silent(unittest.TestCase):
    def test_table(self) -> None:
        for answer, expected in (
            ("[SILENT]", True), ("SILENT", True), ("silent", True), ("  [silent].  ", True), ("**[SILENT]**", True),
            ("NO_REPLY", True), ("no_reply.", True), ("`NO_REPLY`", True),
            ("That was for Stream.\n\n[SILENT]", True), ("[SILENT] (this one was not for me)", True),
            ("", False), ("The fan is silent now.", False), ("Silent mode is on.", False), ("silently done", False),
            ("No reply needed.", False), ("[silent] and then some words", False), ("NO REPLY", False),
            ("I stayed silent", False), ("Done. The tests pass.", False),
        ):
            with self.subTest(answer):
                self.assertIs(cs.silent(answer), expected)


class Dedupe(unittest.TestCase):
    def setUp(self) -> None:
        cs.SEEN.clear()

    def test_seen_once(self) -> None:
        self.assertFalse(cs.duplicate("a", now=1000))
        self.assertTrue(cs.duplicate("a", now=1000))
        self.assertTrue(cs.duplicate("a", now=1000 + cs.SEEN_TTL))
        self.assertFalse(cs.duplicate("b", now=1001))

    def test_forgets_after_a_day(self) -> None:
        self.assertFalse(cs.duplicate("a", now=1000))
        self.assertFalse(cs.duplicate("a", now=1001 + cs.SEEN_TTL))

    def test_bounded(self) -> None:
        for count in range(cs.SEEN_MAX + 500):
            self.assertFalse(cs.duplicate(f"id-{count}", now=1000 + count / 1000))
        self.assertLessEqual(len(cs.SEEN), cs.SEEN_MAX)
        self.assertTrue(cs.duplicate(f"id-{cs.SEEN_MAX + 499}", now=1002))
        self.assertFalse(cs.duplicate("id-0", now=1002))


class Requests(helper.Case):
    """A real listener on a free port, with delivery replaced by a list."""

    def setUp(self) -> None:
        super().setUp()
        self.delivered: list[str] = []
        self.addCleanup(setattr, cs, "deliver", cs.deliver)
        cs.deliver = lambda said: self.delivered.append(said) or "taken"

    def raw(self, server, request: bytes, wait: float = 5) -> bytes:
        with socket.create_connection(("127.0.0.1", server.server_port), timeout=wait) as link:
            link.sendall(request)
            got = b""
            try:
                while chunk := link.recv(65536):
                    got += chunk
            except socket.timeout:
                pass
            return got

    def test_signed_and_forwarded_is_answered_at_once_and_delivered(self) -> None:
        with listening() as server:
            response = ring(server, "Claude Code, run the tests", interaction="i1")
            self.assertEqual(response.status, 200)
            self.assertEqual(response.getheader("Content-Length"), "0")
            self.assertEqual(response.getheader(cs.LISTENER_HEADER), server.instance)
            self.assertTrue(eventually(lambda: self.delivered == ["Claude Code, run the tests"]))
            self.assertEqual(cs.load()["last"]["outcome"], "taken")
            self.assertIsInstance(cs.load()["last_request_at"], float)

    def test_bad_requests(self) -> None:
        body = json.dumps({"text": "hello", "reply": "Sent to Claude Code."}).encode()
        with listening() as server:
            cases = [
                (post(server, body, sign=False), 401, "no signature"),
                (post(server, body, {"X-Stream-Signature": "t=1,v1=00"}, sign=False), 401, "stale signature"),
                (post(server, body, {"X-Stream-Signature": signature(body, secret="swh_wrong")}, sign=False), 401, "wrong secret"),
                (post(server, body, {"X-Stream-Signature": signature(b"other")}, sign=False), 401, "signature of another body"),
                (post(server, body, {"X-Stream-Signature": "garbage;;;=,,,t=t"}, sign=False), 401, "garbage header"),
                (post(server, b"not json"), 400, "signed, not JSON"),
                (post(server, b"\xff\xfe"), 400, "signed, not text"),
                (post(server, b'["text"]'), 400, "signed, a list"),
                (post(server, b'"text"'), 400, "signed, a string"),
                (post(server, b"null"), 400, "signed, null"),
                (post(server, b"[" * 30000), 400, "signed, absurdly nested"),
                (post(server, b""), 400, "signed, empty"),
            ]
            for response, expected, why in cases:
                with self.subTest(why):
                    self.assertEqual(response.status, expected)
                    self.assertEqual(response.getheader("Content-Length"), "0")
            time.sleep(0.3)
            self.assertEqual(self.delivered, [])
            self.assertEqual(self.printed().count("rejected a request: missing or bad signature"), 5)
            self.assertNotIn("hello", self.printed())
            self.assertNotIn("Traceback", self.printed())

    def test_content_length(self) -> None:
        with listening() as server:
            for length, expected in ((b"abc", b"400"), (b"-5", b"400"), (b"1e3", b"400"), (b"", b"400"), (b"9" * 30, b"400"),
                                     (str(cs.BODY_MAX + 1).encode(), b"413"), (b"99999999", b"413")):
                with self.subTest(length):
                    got = self.raw(server, b"POST / HTTP/1.1\r\nHost: x\r\nContent-Length: " + length + b"\r\n\r\n")
                    self.assertEqual(got.split()[1], expected, got)
            got = self.raw(server, b"POST / HTTP/1.1\r\nHost: x\r\n\r\n")
            self.assertEqual(got.split()[1], b"400", "no Content-Length")
            body = b"x" * cs.BODY_MAX
            self.assertEqual(post(server, body, sign=False).status, 401, "a body at the limit is read, then judged")

    def test_other_methods_and_noise(self) -> None:
        with listening() as server:
            link = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            link.request("GET", "/")
            response = link.getresponse()
            self.assertEqual((response.status, response.getheader(cs.LISTENER_HEADER)), (405, server.instance))
            self.assertIn(b"400", self.raw(server, b"\x16\x03\x01 not http at all\r\n\r\n"))
            self.assertEqual(ring(server, "still answering").status, 200)

    def test_stalled_connection_is_dropped(self) -> None:
        before, cs.Handler.timeout = cs.Handler.timeout, 1
        try:
            with listening() as server:
                started = time.time()
                self.raw(server, b"POST / HTTP/1.1\r\nContent-Length: 50\r\n\r\nshort", wait=8)
                self.assertLess(time.time() - started, 6)
                self.assertEqual(ring(server, "still answering").status, 200)
        finally:
            cs.Handler.timeout = before

    def test_no_secret_saved_rejects_everything(self) -> None:
        cs.save(secret="")
        body = b'{"text":"x","reply":"Sent to Claude Code."}'
        with listening() as server:
            self.assertEqual(post(server, body, {"X-Stream-Signature": signature(body, secret="")}, sign=False).status, 401)
            self.assertIn("claude-stream secret", self.printed())

    def test_what_is_ignored_after_a_200(self) -> None:
        with listening() as server:
            for message in ({"reply": "Sent to Claude Code."}, {"text": "", "reply": "Sent to Claude Code."},
                            {"text": "   ", "reply": "Sent to Claude Code."}, {"text": 5, "reply": "Sent to Claude Code."},
                            {"text": ["x"], "reply": "Sent to Claude Code."}, {"text": None}, {}):
                self.assertEqual(post(server, json.dumps(message).encode()).status, 200)
            self.assertEqual(ring(server, "remind me to call mom", reply="OK, reminder set.").status, 200)
            self.assertEqual(ring(server, "an older app sends no reply", reply=None).status, 200)
            self.assertEqual(ring(server, "an empty reply", reply="  ").status, 200)
            self.assertEqual(post(server, json.dumps({"text": "a reply that is not text", "reply": {"a": 1}}).encode()).status, 200)
            self.assertTrue(eventually(lambda: self.printed().count("did not include Stream's answer") == 3))
            self.assertTrue(eventually(lambda: "not for Claude Code; left with Stream (21 chars)" in self.printed()))
            time.sleep(0.3)
            self.assertEqual(self.delivered, [])
            self.assertNotIn("call mom", self.printed())

    def test_duplicates(self) -> None:
        with listening() as server:
            for _ in range(3):
                self.assertEqual(ring(server, "once", interaction="same-id").status, 200)
            for _ in range(2):
                self.assertEqual(ring(server, "twice").status, 200)
            self.assertEqual(ring(server, "other", interaction="other-id").status, 200)
            self.assertTrue(eventually(lambda: sorted(self.delivered) == ["once", "other", "twice", "twice"]))
            time.sleep(0.3)
            self.assertEqual(sorted(self.delivered), ["once", "other", "twice", "twice"])

    def test_a_failing_delivery_is_one_line_not_a_traceback(self) -> None:
        cs.deliver = lambda said: 1 / 0
        with listening() as server:
            self.assertEqual(ring(server, "boom").status, 200)
            self.assertTrue(eventually(lambda: "could not pass on a ring message: ZeroDivisionError" in self.printed()))
            self.assertEqual(ring(server, "still answering").status, 200)

    def test_second_listener_on_the_port_is_refused(self) -> None:
        with listening() as server:
            with self.assertRaises(OSError):
                cs.Listener(server.server_port)


if __name__ == "__main__":
    unittest.main()
