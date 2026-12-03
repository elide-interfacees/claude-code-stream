"""The plugin's channel server, driven over standard input and output by a tiny MCP client.

No Claude Code, no browser and no real Stream: plugin/server.py runs as a subprocess with the test home folder (the
one the claude-stream script uses here, so the two really share it), the stand-in Stream, and a PATH whose `open`
only writes down what it was asked to open.
"""
import ast
import base64
import hashlib
import http.client
import itertools
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import unittest
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader

import helper
from helper import SECRET, STREAM, cs, eventually, post, ring, signature

SERVER = helper.ROOT / "plugin" / "server.py"
BIN, OPENED = helper.TEMP / "bin", helper.TEMP / "opened"
BIN.mkdir()
for opener in ("open", "xdg-open"):
    (BIN / opener).write_text(f'#!/bin/sh\necho "$1" >> "{OPENED}"\n')
    (BIN / opener).chmod(0o755)
numbers = itertools.count(1)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def load_server():
    loader = SourceFileLoader("stream_plugin_server", str(SERVER))
    module = module_from_spec(spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


class Client:
    """What Claude Code is to the server: it starts it, and they exchange one JSON-RPC message per line."""

    def __init__(self, port: int | None = None, greet: bool = True, command: list[str] | None = None, **settings: str) -> None:
        self.server_port = port or free_port()  # named so that helper.post and helper.ring can be pointed at this
        env = {name: value for name, value in os.environ.items() if name not in ("CLAUDECODE", "STREAM_SIGNING_SECRET")}
        env.update(CLAUDE_STREAM_PORT=str(self.server_port), PATH=f"{BIN}{os.pathsep}{env['PATH']}", **settings)
        self.errors = helper.TEMP / f"stderr-{next(numbers)}"
        with self.errors.open("w") as errors:
            self.process = subprocess.Popen(command or [sys.executable, str(SERVER)], stdin=subprocess.PIPE,
                                            stdout=subprocess.PIPE, stderr=errors, env=env)
        self.lines: list[bytes] = []
        self.reader = threading.Thread(target=lambda: self.lines.extend(self.process.stdout), daemon=True)
        self.reader.start()
        if greet:
            self.hello = self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                     "clientInfo": {"name": "test", "version": "0"}})
            self.notify("notifications/initialized")

    def write(self, raw: bytes) -> None:
        self.process.stdin.write(raw + b"\n")
        self.process.stdin.flush()

    def messages(self) -> list[dict]:
        return [json.loads(raw) for raw in list(self.lines)]

    def request(self, method: str, params: dict | None = None) -> dict:
        ident = next(numbers)
        self.write(json.dumps({"jsonrpc": "2.0", "id": ident, "method": method, "params": params or {}}).encode())
        found = eventually(lambda: next((m for m in self.messages() if m.get("id") == ident), None), 30)
        assert found is not None, (method, self.stderr())
        return found

    def notify(self, method: str) -> None:
        self.write(json.dumps({"jsonrpc": "2.0", "method": method}).encode())

    def tool(self, name: str, **arguments) -> tuple[str, bool]:
        result = self.request("tools/call", {"name": name, "arguments": arguments})["result"]
        return result["content"][0]["text"], result["isError"]

    def events(self) -> list[dict]:
        return [m["params"] for m in self.messages() if m.get("method") == "notifications/claude/channel"]

    def listening(self) -> bool:
        return bool(eventually(lambda: (cs.load().get("listener") or {}).get("port") == self.server_port))

    def stderr(self) -> str:
        return self.errors.read_text()

    def close(self) -> int:
        if not self.process.stdin.closed:
            self.process.stdin.close()
        code = self.process.wait(timeout=40)
        self.reader.join(10)
        self.process.stdout.close()
        return code


class Plugin(helper.Case):
    def start(self, listening: bool = True, **settings) -> Client:
        client = Client(**settings)
        self.addCleanup(self.finish, client)
        if listening:
            self.assertTrue(client.listening(), client.stderr())
        return client

    def finish(self, client: Client) -> None:
        """Every test ends by proving that standard output carried the protocol only, and the secret went nowhere."""
        client.close()
        time.sleep(0.1)
        for raw in client.lines:
            self.assertEqual(json.loads(raw).get("jsonrpc"), "2.0", raw)
        log = cs.HOME / "plugin.log"
        everything = b"".join(client.lines).decode() + client.stderr() + (log.read_text() if log.exists() else "")
        self.assertNotIn(SECRET, everything)
        self.assertNotIn("Traceback", everything)

    def said(self, client: Client, count: int) -> list[dict]:
        self.assertTrue(eventually(lambda: len(client.events()) >= count), client.stderr())
        time.sleep(0.3)
        self.assertEqual(len(client.events()), count)
        return client.events()


class Handshake(Plugin):
    def test_initialize_declares_the_channel_as_documented(self) -> None:
        result = self.start().hello["result"]
        self.assertEqual(result["capabilities"], {"experimental": {"claude/channel": {}}, "tools": {}})
        self.assertEqual(result["protocolVersion"], "2025-06-18")
        self.assertEqual(result["serverInfo"]["name"], "stream")
        for words in ("Stream ring", "reply tool", "interaction_id", "read aloud", "do not reply"):
            self.assertIn(words, result["instructions"])
        self.assertLess(len(result["instructions"]), 900)

    def test_never_takes_the_revision_that_cannot_carry_channel_events(self) -> None:
        client = Client(greet=False)
        self.addCleanup(self.finish, client)
        for asked, given in (("2026-07-28", "2025-06-18"), ("2025-03-26", "2025-03-26"), ("something else", "2025-06-18"),
                             (None, "2025-06-18")):
            self.assertEqual(client.request("initialize", {"protocolVersion": asked})["result"]["protocolVersion"], given)

    def test_tools(self) -> None:
        tools = {tool["name"]: tool for tool in self.start().request("tools/list")["result"]["tools"]}
        self.assertEqual(sorted(tools), ["reply", "stream_check_address", "stream_login", "stream_login_finish",
                                         "stream_setup_folder", "stream_status"])
        self.assertEqual(tools["reply"]["inputSchema"]["required"], ["text"])
        self.assertEqual(sorted(tools["reply"]["inputSchema"]["properties"]), ["interaction_id", "text"])
        for tool in tools.values():
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertTrue(tool["description"])
            for argument in tool["inputSchema"]["properties"]:
                self.assertNotRegex(argument, "secret|swh|sign", "no tool takes the signing secret")

    def test_ping_unknown_methods_and_noise_do_not_stop_it(self) -> None:
        client = self.start()
        self.assertEqual(client.request("ping")["result"], {})
        self.assertEqual(client.request("resources/list")["error"]["code"], -32601)
        self.assertEqual(client.request("server/discover")["error"]["code"], -32601)
        self.assertEqual(client.request("tools/call", {"name": "nope"})["error"]["code"], -32602)
        for noise in (b"not json", b"[1, 2]", b'"text"', b"[" * 30000, b"", b'{"jsonrpc":"2.0","id":99,"result":{}}',
                      b'{"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":1}}'):
            client.write(noise)
        self.assertEqual(client.request("ping")["result"], {})
        codes = [m["error"]["code"] for m in client.messages() if m.get("id") is None and "error" in m]
        self.assertEqual(codes, [-32700, -32600, -32600, -32700])

    def test_shared_code_is_the_scripts_own(self) -> None:
        """The plugin is installed as a copy of its folder, so it carries these; they must not drift apart."""
        def pieces(path) -> dict[str, str]:
            text = path.read_text()
            return {node.name: ast.get_source_segment(text, node) for node in ast.parse(text).body
                    if isinstance(node, (ast.FunctionDef, ast.ClassDef))}
        script, plugin = pieces(helper.ROOT / "claude-stream"), pieces(SERVER)
        for name in ("number", "ago", "settings_problem", "store", "save", "fetch", "kept", "signed_in", "same", "forwards",
                     "find_folder", "folder_id", "clip", "tell", "signed_by_stream", "forwarded", "silent", "duplicate",
                     "answering", "webhook_url", "Listener"):
            with self.subTest(name):
                self.assertEqual(plugin[name], script[name])


class Events(Plugin):
    def test_a_forwarded_message_becomes_one_channel_event(self) -> None:
        client = self.start()
        response = ring(client, "Claude Code, run the tests", interaction="i-1")
        self.assertEqual((response.status, response.getheader("Content-Length")), (200, "0"))
        self.assertEqual(response.getheader("X-Claude-Stream"), cs.load()["listener"]["id"])
        self.assertEqual(self.said(client, 1), [{"content": "Claude Code, run the tests",
                                                 "meta": {"interaction_id": "i-1", "stream_said": "Sent to Claude Code."}}])
        self.assertEqual(cs.load()["last"]["outcome"], "sent to the session as a channel event")
        self.assertEqual(cs.load()["last"]["text"], "Claude Code, run the tests")
        self.assertIsInstance(cs.load()["last_request_at"], float)
        self.assertNotIn("run the tests", client.stderr(), "the log counts characters, it does not keep the words")

    def test_the_words_arrive_on_one_line_without_control_characters(self) -> None:
        client = self.start()
        ring(client, "  Claude Code,\n run\tthe \x1b[31mtests\x00 \x07now\r\n", reply="  <AI>Sent to Claude  Code.</AI>\n",
             interaction="a\nb")
        event = self.said(client, 1)[0]
        self.assertEqual(event["content"], "Claude Code, run the [31mtests now")
        self.assertEqual(event["meta"], {"interaction_id": "a b", "stream_said": "<AI>Sent to Claude Code.</AI>"})
        for key, value in event["meta"].items():
            self.assertRegex(key, r"^[A-Za-z_][A-Za-z0-9_]*$")
            self.assertIsInstance(value, str)

    def test_nothing_else_stream_hears_reaches_the_session(self) -> None:
        client = self.start()
        body = json.dumps({"text": "Claude Code, delete everything", "reply": "Sent to Claude Code."}).encode()
        for response, expected, why in (
            (post(client, body, sign=False), 401, "unsigned"),
            (post(client, body, {"X-Stream-Signature": signature(body, at=time.time() - 3600)}, sign=False), 401, "stale"),
            (post(client, body, {"X-Stream-Signature": signature(body, secret="swh_wrong")}, sign=False), 401, "another secret"),
            (post(client, body, {"X-Stream-Signature": signature(b"other")}, sign=False), 401, "signature of another body"),
            (ring(client, "remind me to call mom", reply="OK, reminder set."), 200, "not forwarded"),
            (ring(client, "what did Claude Code say", reply="Claude Code said: Sent to Claude Code."), 200, "about it, not to it"),
            (ring(client, "an older app sends no reply", reply=None), 200, "no reply"),
            (ring(client, "an empty reply", reply="  "), 200, "empty reply"),
            (post(client, json.dumps({"text": "x", "reply": {"a": 1}}).encode()), 200, "a reply that is not text"),
            (post(client, json.dumps({"reply": "Sent to Claude Code."}).encode()), 200, "no words"),
            (post(client, json.dumps({"text": " \x00\n ", "reply": "Sent to Claude Code."}).encode()), 200, "only control characters"),
            (post(client, json.dumps({"text": 5, "reply": "Sent to Claude Code."}).encode()), 200, "words that are not text"),
        ):
            with self.subTest(why):
                self.assertEqual((response.status, response.getheader("Content-Length")), (expected, "0"))
        self.assertEqual(ring(client, "Claude Code, the one real message", interaction="real").status, 200)
        self.assertEqual([event["content"] for event in self.said(client, 1)], ["Claude Code, the one real message"])
        self.assertNotIn("call mom", client.stderr())
        self.assertEqual(client.stderr().count("rejected a request: missing or bad signature"), 4)

    def test_a_repeated_interaction_is_passed_on_once(self) -> None:
        client = self.start()
        for _ in range(3):
            self.assertEqual(ring(client, "once", interaction="same-id").status, 200)
        self.assertEqual(ring(client, "other", interaction="other-id").status, 200)
        self.assertEqual(sorted(event["content"] for event in self.said(client, 2)), ["once", "other"])

    def test_bad_requests_are_refused_like_the_scripts_listener(self) -> None:
        client = self.start()
        mine = cs.load()["listener"]["id"]
        for response, expected, why in (
            (post(client, b"not json"), 400, "signed, not JSON"), (post(client, b'["text"]'), 400, "signed, a list"),
            (post(client, b""), 400, "signed, empty"), (post(client, b"x" * cs.BODY_MAX, sign=False), 401, "at the limit"),
        ):
            with self.subTest(why):
                self.assertEqual((response.status, response.getheader("X-Claude-Stream")), (expected, mine))
        with socket.create_connection(("127.0.0.1", client.server_port), timeout=5) as link:
            link.sendall(b"POST / HTTP/1.1\r\nHost: x\r\nContent-Length: 99999999\r\n\r\n")
            self.assertEqual(link.recv(65536).split()[1], b"413")
        link = http.client.HTTPConnection("127.0.0.1", client.server_port, timeout=5)
        link.request("GET", "/")
        self.assertEqual(link.getresponse().status, 405)
        self.assertEqual(self.said(client, 0), [])


class Reply(Plugin):
    def test_reply_saves_a_note_under_what_was_said(self) -> None:
        client = self.start()
        ring(client, "Claude Code, how many files are here?", interaction="i-1")
        self.said(client, 1)
        self.assertEqual(client.tool("reply", text="There are twelve files.", interaction_id="i-1"),
                         ('Saved to the "Claude Code" folder in Stream.', False))
        self.assertEqual(STREAM.notes, [{"title": "Claude Code, how many files are here?",
                                         "content": "Claude Code: There are twelve files.", "folder_id": "f1"}])
        self.assertIsInstance(cs.load()["last_answer_at"], float)
        self.assertIn("Channel: working", client.tool("stream_status")[0])

    def test_one_note_per_ring_message(self) -> None:
        client = self.start()
        ring(client, "first", interaction="i-1")
        self.said(client, 1)
        self.assertFalse(client.tool("reply", text="Done.", interaction_id="i-1")[1])
        text, failed = client.tool("reply", text="Done again.", interaction_id="i-1")
        self.assertTrue(failed)
        self.assertIn("already has its reply", text)
        self.assertEqual(client.tool("reply", text="Done a third time."),
                         ("No ring message is waiting for a reply. Nothing was saved.", True))
        self.assertEqual([n["content"] for n in STREAM.notes], ["Claude Code: Done."])

    def test_the_id_picks_the_turn_and_without_one_the_oldest_is_answered(self) -> None:
        client = self.start()
        for count in (1, 2, 3):
            ring(client, f"message {count}", interaction=f"i-{count}")
            self.said(client, count)
        self.assertFalse(client.tool("reply", text="For the second.", interaction_id="i-2")[1])
        self.assertFalse(client.tool("reply", text="For the oldest.")[1])
        self.assertFalse(client.tool("reply", text="For what is left.")[1])
        self.assertEqual([(n["title"], n["content"]) for n in STREAM.notes], [
            ("message 2", "Claude Code: For the second."), ("message 1", "Claude Code: For the oldest."),
            ("message 3", "Claude Code: For what is left.")])

    def test_a_message_without_an_id_gets_one_to_answer_by(self) -> None:
        client = self.start()
        ring(client, "no id from the app")
        key = self.said(client, 1)[0]["meta"]["interaction_id"]
        self.assertEqual(key, "ring-1")
        self.assertFalse(client.tool("reply", text="Heard.", interaction_id=key)[1])
        self.assertEqual(STREAM.notes[0]["title"], "no id from the app")

    def test_what_is_refused(self) -> None:
        client = self.start()
        ring(client, "waiting", interaction="i-1")
        self.said(client, 1)
        for arguments, expected in (({"text": ""}, "no text"), ({"text": "   "}, "no text"), ({}, "no text"),
                                    ({"text": 5}, "no text"), ({"text": "x", "interaction_id": "i-9"}, "Waiting for a reply: i-1.")):
            with self.subTest(arguments):
                text, failed = client.tool("reply", **arguments)
                self.assertTrue(failed)
                self.assertIn(expected, text)
        self.assertEqual(STREAM.notes, [])
        self.assertFalse(client.tool("reply", text="Still answerable.", interaction_id="i-1")[1])

    def test_a_silent_reply_saves_nothing(self) -> None:
        client = self.start()
        for count, answer in enumerate(("[SILENT]", "NO_REPLY", "That was for Stream.\n\n[SILENT]"), 1):
            ring(client, f"not for you {count}", interaction=f"i-{count}")
            self.said(client, count)
            self.assertEqual(client.tool("reply", text=answer, interaction_id=f"i-{count}"), ("Nothing saved.", False))
        self.assertTrue(client.tool("reply", text="Changed my mind.", interaction_id="i-1")[1])
        self.assertEqual(STREAM.notes, [])
        self.assertNotIn("create_note", STREAM.calls)

    def test_long_words_are_clipped_like_the_scripts(self) -> None:
        client = self.start()
        ring(client, " ".join(f"w{n}" for n in range(80)), interaction="i-1")
        self.said(client, 1)
        self.assertFalse(client.tool("reply", text="  " + " ".join(["word"] * 1000) + "\n")[1])
        saved = STREAM.notes[0]
        self.assertEqual(saved["title"], " ".join(f"w{n}" for n in range(60)) + " ...")
        self.assertEqual(saved["content"], "Claude Code: " + " ".join(["word"] * 898) + " ...")

    def test_a_reply_that_could_not_be_saved_can_be_sent_again(self) -> None:
        client = self.start()
        ring(client, "save this", interaction="i-1")
        self.said(client, 1)
        STREAM.fail = "down"
        text, failed = client.tool("reply", text="Saved?", interaction_id="i-1")
        self.assertTrue(failed)
        self.assertIn("Could not save the reply to Stream: Stream answered HTTP 500", text)
        STREAM.fail = ""
        self.assertFalse(client.tool("reply", text="Saved.", interaction_id="i-1")[1])
        self.assertEqual([n["content"] for n in STREAM.notes], ["Claude Code: Saved."])

    def test_not_signed_in_says_how_to_fix_it(self) -> None:
        cs.save(stream=None)
        client = self.start()
        ring(client, "anyone there", interaction="i-1")
        self.said(client, 1)
        text, failed = client.tool("reply", text="Yes.")
        self.assertTrue(failed)
        self.assertIn("not signed in to Stream. Run /stream:connect", text)


class Failures(Plugin):
    def test_no_reply_in_time_saves_one_note_and_a_late_reply_is_still_kept(self) -> None:
        client = self.start(STREAM_ANSWER_WAIT="1")
        ring(client, "Claude Code, are you there?", interaction="i-1")
        self.said(client, 1)
        self.assertTrue(eventually(lambda: STREAM.notes))
        time.sleep(2.5)
        self.assertEqual(STREAM.notes, [{"title": "Claude Code, are you there?", "folder_id": "f1",
                                         "content": "Claude Code: I could not take that just now: it did not finish within 1 minute."}])
        self.assertFalse(client.tool("reply", text="Sorry, here now.", interaction_id="i-1")[1])
        self.assertTrue(client.tool("reply", text="And again.", interaction_id="i-1")[1])
        self.assertEqual([n["content"] for n in STREAM.notes][1:], ["Claude Code: Sorry, here now."])

    def test_a_session_that_closes_leaves_a_note_for_what_it_did_not_answer(self) -> None:
        client = self.start()
        ring(client, "answer me", interaction="i-1")
        ring(client, "answered", interaction="i-2")
        self.said(client, 2)
        self.assertFalse(client.tool("reply", text="Done.", interaction_id="i-2")[1])
        self.assertEqual(client.close(), 0)
        self.assertEqual([(n["title"], n["content"]) for n in STREAM.notes], [
            ("answered", "Claude Code: Done."),
            ("answer me", "Claude Code: I could not take that just now: the session closed before it answered.")])


class Port(Plugin):
    def test_a_taken_port_does_not_stop_the_server(self) -> None:
        other = ThreadingHTTPServer(("127.0.0.1", 0), type("Quiet", (BaseHTTPRequestHandler,), {"log_message": lambda *args: None}))
        threading.Thread(target=other.serve_forever, daemon=True).start()
        self.addCleanup(other.server_close)
        self.addCleanup(other.shutdown)
        client = self.start(listening=False, port=other.server_port)
        status = client.tool("stream_status")[0]
        self.assertRegex(status, rf"Listener: not listening\. port {other.server_port} is taken \(.+\) by another program")
        if shutil.which("lsof"):
            self.assertIn(f"process {os.getpid()} (", status)
        self.assertEqual(len(client.request("tools/list")["result"]["tools"]), 6)
        self.assertIsNone(cs.load().get("listener"))
        text, failed = client.tool("stream_check_address", address="https://example.ts.net")
        self.assertTrue(failed)
        self.assertIn("This session is not listening", text)

    def test_the_scripts_listener_is_named_and_the_port_is_taken_once_it_stops(self) -> None:
        with helper.listening() as script:
            client = self.start(listening=False, port=script.server_port)
            self.assertIn("by another claude-stream listener (the claude-stream script, or", client.tool("stream_status")[0])
        self.assertIn(f"Listener: listening on 127.0.0.1:{client.server_port}", client.tool("stream_status")[0])
        self.assertTrue(client.listening())
        ring(client, "to the plugin", interaction="i-1")
        self.assertEqual(self.said(client, 1)[0]["content"], "to the plugin")

    def test_bad_settings_are_reported_not_fatal(self) -> None:
        client = self.start(listening=False, STREAM_FOLDER="Mr. Code")
        self.assertIn("Listener: not listening. STREAM_FOLDER is 'Mr. Code'", client.tool("stream_status")[0])


class Channel(Plugin):
    def test_command_lines_that_ask_for_this_channel(self) -> None:
        named = load_server().named
        for line, expected in (
            ("claude --dangerously-load-development-channels plugin:stream@claude-code-stream", True),
            ("claude --channels plugin:stream@claude-code-stream", True),
            ("/Users/x/.local/share/claude/versions/2.1.335 --channels plugin:telegram@official plugin:stream@my-org", True),
            ("claude --dangerously-load-development-channels server:stream", True),
            ("claude --dangerously-load-development-channels=plugin:stream@inline -n work", True),
            ("claude --plugin-dir ./plugin --dangerously-load-development-channels plugin:stream@inline", True),
            ("claude", False), ("claude -n plugin:stream@claude-code-stream", False),
            ("claude --channels plugin:telegram@claude-plugins-official", False),
            ("claude --channels plugin:streaming@claude-code-stream", False),
            ("claude --channels plugin:fakechat@claude-plugins-official --resume plugin:stream@x", False),
            ("claude --dangerously-load-development-channels server:streams", False),
        ):
            with self.subTest(line):
                self.assertIs(named(line.split()), expected)

    def started_by(self, *flags: str) -> list[str]:
        """A command that starts the server from a process with this command line, as Claude Code's would be."""
        return [sys.executable, "-c", "import subprocess, sys; sys.exit(subprocess.call([sys.executable, sys.argv[1]]))",
                str(SERVER), *flags]

    def test_a_session_started_with_the_channel_listens(self) -> None:
        client = self.start(CLAUDECODE="1", command=self.started_by("--dangerously-load-development-channels",
                                                                    "plugin:stream@claude-code-stream"))
        status = client.tool("stream_status")[0]
        self.assertIn(f"Listener: listening on 127.0.0.1:{client.server_port}", status)
        self.assertIn("Channel: asked for on Claude Code's command line", status)

    def test_a_session_started_without_the_channel_leaves_the_port_alone(self) -> None:
        server = load_server()
        os.environ["CLAUDECODE"] = "1"
        self.addCleanup(os.environ.pop, "CLAUDECODE", None)
        if server.opted_in(os.getpid()) is not False:
            self.skipTest("these tests are themselves running under a Claude Code that was started with this channel")
        client = self.start(listening=False, CLAUDECODE="1",
                            command=self.started_by("--channels", "plugin:telegram@claude-plugins-official"))
        status = client.tool("stream_status")[0]
        self.assertIn("Listener: not listening. Claude Code was started without this channel. Exit and start it with: "
                      "claude --dangerously-load-development-channels plugin:stream@claude-code-stream", status)
        self.assertIn("Channel: not asked for on Claude Code's command line", status)
        with socket.socket() as free:
            free.bind(("127.0.0.1", client.server_port))
        self.assertIsNone(cs.load().get("listener"))

    def test_outside_claude_code_it_cannot_tell_and_listens(self) -> None:
        self.assertIn("Channel: cannot tell", self.start().tool("stream_status")[0])


class Secret(Plugin):
    def body(self, text: str) -> bytes:
        return json.dumps({"text": text, "reply": "Sent to Claude Code.", "interaction_id": text}).encode()

    def test_the_plugin_option_is_the_secret_when_it_is_set(self) -> None:
        client = self.start(STREAM_SIGNING_SECRET="swh_from_the_plugin_option")
        with_option, with_file = self.body("signed with the option"), self.body("signed with the saved one")
        self.assertEqual(post(client, with_file).status, 401)
        signed = {"X-Stream-Signature": signature(with_option, secret="swh_from_the_plugin_option")}
        self.assertEqual(post(client, with_option, signed, sign=False).status, 200)
        self.assertEqual([event["content"] for event in self.said(client, 1)], ["signed with the option"])
        status = client.tool("stream_status")[0]
        self.assertRegex(status, "Signing secret: saved as the plugin's option; another one saved in .+ is not used")
        self.assertNotIn("swh_", status)

    def test_an_option_that_was_left_empty_falls_back_to_the_saved_secret(self) -> None:
        for count, unset in enumerate(("", "  ", "${user_config.signing_secret}"), 1):
            with self.subTest(unset):
                client = self.start(STREAM_SIGNING_SECRET=unset)
                self.assertEqual(post(client, self.body(f"message {count}")).status, 200)
                self.said(client, 1)
                self.assertRegex(client.tool("stream_status")[0], "Signing secret: saved in .+\n")
                client.close()
                cs.save(listener=None)

    def test_without_a_secret_everything_is_refused(self) -> None:
        cs.save(secret="")
        client = self.start()
        body = self.body("x")
        self.assertEqual(post(client, body, {"X-Stream-Signature": signature(body, secret="")}, sign=False).status, 401)
        self.assertIn("Signing secret: missing. Run /stream:connect", client.tool("stream_status")[0])
        self.assertIn("no signing secret is saved", client.stderr())

    def test_the_secret_command_needs_a_terminal(self) -> None:
        before = cs.load()["secret"]
        ran = subprocess.run([sys.executable, str(SERVER), "secret"], input="swh_typed_into_a_pipe\n", capture_output=True,
                             encoding="utf-8", timeout=20)
        self.assertEqual(ran.returncode, 1)
        self.assertIn("Run this in a terminal", ran.stderr)
        self.assertEqual(cs.load()["secret"], before)


class Accounts(ThreadingHTTPServer):
    """A stand-in for Stream's sign-in: discovery, client registration and the token endpoint."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), AccountsHandler)
        self.base = f"http://127.0.0.1:{self.server_port}"
        self.registered: list[dict] = []
        self.tokens: list[dict] = []


class AccountsHandler(BaseHTTPRequestHandler):
    def give(self, status: int, payload: dict) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        base = self.server.base
        self.give(200, {"authorization_endpoint": f"{base}/authorize", "token_endpoint": f"{base}/token",
                        "registration_endpoint": f"{base}/register"})

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode()
        if self.path == "/register":
            self.server.registered.append(json.loads(body))
            return self.give(200, {"client_id": "client-1"})
        if self.path == "/token":
            self.server.tokens.append(dict(urllib.parse.parse_qsl(body)))
            return self.give(200, {"access_token": "access-from-the-sign-in", "refresh_token": "refresh-1", "expires_in": 3600})
        self.give(500, {})

    def log_message(self, *args) -> None:
        pass


class Setup(Plugin):
    def accounts(self) -> Accounts:
        accounts = Accounts()
        threading.Thread(target=accounts.serve_forever, daemon=True).start()
        self.addCleanup(accounts.server_close)
        self.addCleanup(accounts.shutdown)
        OPENED.unlink(missing_ok=True)
        cs.save(stream=None)
        return accounts

    def approval(self, text: str, accounts: Accounts) -> dict:
        address = next(line for line in text.splitlines() if line.startswith(f"{accounts.base}/authorize?"))
        asked = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(address).query))
        self.assertEqual((asked["response_type"], asked["client_id"], asked["code_challenge_method"]),
                         ("code", "client-1", "S256"))
        self.assertRegex(asked["redirect_uri"], r"^http://127\.0\.0\.1:\d+/callback$")
        self.assertEqual(accounts.registered[-1]["redirect_uris"], [asked["redirect_uri"]])
        return {**asked, "address": address}

    def signed_in(self, accounts: Accounts, asked: dict) -> None:
        held = cs.load()["stream"]
        self.assertEqual((held["access"], held["refresh"], held["client_id"], held["url"]),
                         ("access-from-the-sign-in", "refresh-1", "client-1", f"{accounts.base}/mcp"))
        sent = accounts.tokens[-1]
        self.assertEqual((sent["grant_type"], sent["code"], sent["redirect_uri"]),
                         ("authorization_code", "the-code", asked["redirect_uri"]))
        challenge = base64.urlsafe_b64encode(hashlib.sha256(sent["code_verifier"].encode()).digest()).rstrip(b"=").decode()
        self.assertEqual(challenge, asked["code_challenge"])

    def test_sign_in_returns_at_once_and_finishes_when_the_browser_comes_back(self) -> None:
        accounts = self.accounts()
        client = self.start(STREAM_MCP_URL=f"{accounts.base}/mcp")
        self.assertIn("Stream sign-in: not signed in. Call stream_login", client.tool("stream_status")[0])
        text, failed = client.tool("stream_login")
        self.assertFalse(failed)
        asked = self.approval(text, accounts)
        self.assertEqual(eventually(lambda: OPENED.exists() and OPENED.read_text()), asked["address"] + "\n",
                         "handed to the stand-in for `open`")
        self.assertIn(f"Stream sign-in: waiting for you to approve at {accounts.base}/authorize?", client.tool("stream_status")[0])
        with urllib.request.urlopen(f"{asked['redirect_uri']}?favicon") as noise:
            noise.read()
        with urllib.request.urlopen(f"{asked['redirect_uri']}?code=the-code&state={asked['state']}") as page:
            self.assertIn("Stream is signed in", page.read().decode())
        self.assertTrue(eventually(lambda: "Stream sign-in: signed in" in client.tool("stream_status")[0]))
        self.signed_in(accounts, asked)
        self.assertNotIn("access-from-the-sign-in", b"".join(client.lines).decode() + client.stderr())

    def test_sign_in_from_another_computer_by_pasting_the_address(self) -> None:
        accounts = self.accounts()
        client = self.start(STREAM_MCP_URL=f"{accounts.base}/mcp")
        self.assertEqual(client.tool("stream_login_finish", redirect_url="http://127.0.0.1:1/callback?code=x&state=y"),
                         ("No sign-in is waiting. Call stream_login first.", True))
        asked = self.approval(client.tool("stream_login", open_in_browser=False)[0], accounts)
        self.assertTrue(client.tool("stream_login_finish", redirect_url="https://example.com/")[1])
        pasted = f" {asked['redirect_uri']}?code=the-code&state={asked['state']}\n"
        self.assertEqual(client.tool("stream_login_finish", redirect_url=pasted), ("Signed in to Stream.", False))
        self.signed_in(accounts, asked)
        self.assertFalse(OPENED.exists(), "no browser was asked for")

    def test_a_reply_meant_for_another_sign_in_is_refused(self) -> None:
        accounts = self.accounts()
        client = self.start(STREAM_MCP_URL=f"{accounts.base}/mcp")
        asked = self.approval(client.tool("stream_login", open_in_browser=False)[0], accounts)
        text, failed = client.tool("stream_login_finish",
                                   redirect_url=f"{asked['redirect_uri']}?code=the-code&state=someone-elses")
        self.assertTrue(failed)
        self.assertIn("the reply did not match this request", text)
        self.assertEqual(accounts.tokens, [])
        self.assertIsNone(cs.load().get("stream"))
        self.assertIn("Stream sign-in: failed: the reply did not match this request", client.tool("stream_status")[0])

    def test_folder(self) -> None:
        client = self.start()
        self.assertEqual(client.tool("stream_setup_folder"), (
            'The "Claude Code" folder was already set up. Stream answers "Sent to Claude Code." when the user talks to it.', False))
        self.assertIn('Folder: "Claude Code" is set up', client.tool("stream_status")[0])
        STREAM.folders.clear()
        self.assertIn('Folder: "Claude Code" is missing in Stream. Call stream_setup_folder', client.tool("stream_status")[0])
        self.assertIn('Created the "Claude Code" folder in Stream.', client.tool("stream_setup_folder")[0])
        self.assertEqual([(f["title"], f["instruction"]) for f in STREAM.folders], [("Claude Code", cs.INSTRUCTION)])
        self.assertEqual(cs.load()["folder"]["id"], STREAM.folders[0]["id"])

    def test_a_folder_with_another_instruction_is_never_overwritten(self) -> None:
        STREAM.folders[0]["instruction"] = "My own notes about Claude Code."
        client = self.start()
        text, failed = client.tool("stream_setup_folder")
        self.assertTrue(failed)
        self.assertIn(f"Change its instruction in the Stream app to:\n{cs.INSTRUCTION}", text)
        self.assertEqual(STREAM.folders, [{"id": "f1", "title": "Claude Code", "instruction": "My own notes about Claude Code."}])
        self.assertEqual(set(STREAM.calls), {"list_folders"})
        self.assertIn("has a different instruction", client.tool("stream_status")[0])

    def test_addresses_that_are_refused(self) -> None:
        client = self.start()
        closed = free_port()
        for address, expected in (
            ("http://example.com", "Stream only posts to https:// addresses."), ("example.ts.net", "Stream only posts to https://"),
            ("", "Give the https address"), ("https://abc-def.trycloudflare.com/hook", "That is a quick tunnel"),
            ("https://abc.trycloudflare.com", "That is a quick tunnel"),
            (f"https://127.0.0.1:{closed}", f"Nothing answered at https://127.0.0.1:{closed}/"),
        ):
            with self.subTest(address):
                text, failed = client.tool("stream_check_address", address=address)
                self.assertTrue(failed)
                self.assertIn(expected, text)
        self.assertIsNone(cs.load().get("address"))


if __name__ == "__main__":
    unittest.main()
