"""Loads claude-stream for tests with nothing real within reach.

- tmux: its own server in a temp directory (TMUX_TMPDIR), never the one you use.
- Stream: a local stand-in server (STREAM_MCP_URL), never a real account.
- Claude Code: no real session list, inbox sockets or transcripts unless a test supplies them.
"""
import atexit
import hashlib
import hmac
import http.client
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMP = Path(tempfile.mkdtemp(prefix="cs-"))
SECRET = "swh_test_0123456789abcdef"
FAKE_CLAUDE = str(Path(__file__).with_name("fake_claude.py"))


class Stream:
    """A stand-in for Stream's MCP endpoint and token endpoint."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.folders = [{"id": "f1", "title": "Claude Code", "instruction": cs.INSTRUCTION if "cs" in globals() else ""}]
        self.notes: list[dict] = []
        self.calls: list[str] = []
        self.refreshes: list[str] = []
        self.fail = ""  # "auth": HTTP 401, "down": HTTP 500, "refuse": the tool answers {"error": ...}

    def tool(self, name: str, arguments: dict) -> dict:
        self.calls.append(name)
        if self.fail == "refuse":
            return {"error": "refused for a test"}
        if name == "list_folders":
            return {"folders": self.folders}
        if name == "create_folder":
            folder = {"id": f"f{len(self.folders) + 2}", "title": arguments["title"], "instruction": arguments["instruction"]}
            self.folders.append(folder)
            return folder
        if name == "create_note":
            if not any(folder["id"] == arguments.get("folder_id") for folder in self.folders):
                return {"error": "not found"}
            self.notes.append(arguments)
            return {"id": f"n{len(self.notes)}"}
        return {"error": f"unknown tool {name}"}


STREAM = Stream()


class StreamHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        if self.path == "/token":
            STREAM.refreshes.append(body.decode())
            time.sleep(0.2)
            return self.reply(200, {"access_token": f"fresh-{len(STREAM.refreshes)}", "refresh_token": f"r{len(STREAM.refreshes) + 1}", "expires_in": 3600})
        if STREAM.fail in ("auth", "down"):
            return self.reply(401 if STREAM.fail == "auth" else 500, {})
        message = json.loads(body)
        if "id" not in message:
            return self.reply(202, None)
        if message["method"] == "tools/call":
            answer = STREAM.tool(message["params"]["name"], message["params"]["arguments"])
            result = {"content": [{"type": "text", "text": json.dumps(answer)}]}
        else:
            result = {"tools": []}
        self.reply(200, {"jsonrpc": "2.0", "id": message["id"], "result": result})

    def reply(self, status: int, payload) -> None:
        data = b"" if payload is None else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Mcp-Session-Id", "test")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args) -> None:
        pass


stream_server = ThreadingHTTPServer(("127.0.0.1", 0), StreamHandler)
stream_server.daemon_threads = True
threading.Thread(target=stream_server.serve_forever, daemon=True).start()
STREAM_URL = f"http://127.0.0.1:{stream_server.server_port}/mcp"

for name in ("TMUX", "TMUX_PANE", "STREAM_FOLDER", "STREAM_RING_TAG", "STREAM_ANSWER_WAIT", "CLAUDE_STREAM_PORT", "PORT"):
    os.environ.pop(name, None)
(TEMP / "tmux").mkdir()
(TEMP / "user").mkdir()
# HOME too: no ~/.tmux.conf, no real ~/.claude, and the tmux server the tests start inherits it.
os.environ.update(TMUX_TMPDIR=str(TEMP / "tmux"), HOME=str(TEMP / "user"), CLAUDE_STREAM_HOME=str(TEMP / "home"), STREAM_MCP_URL=STREAM_URL)


def load_script(name: str = "claude_stream"):
    loader = SourceFileLoader(name, str(ROOT / "claude-stream"))
    module = module_from_spec(spec_from_loader(name, loader))
    sys.modules[name] = module
    loader.exec_module(module)
    assert module.PROJECTS == TEMP / "user/.claude/projects"
    module.SOCKS = TEMP / "socks"
    module.sessions = lambda: []
    return module


cs = load_script()
cs.PROJECTS.mkdir(parents=True)
cs.SOCKS.mkdir()
STREAM.reset()


def fresh_config(**extra) -> None:
    shutil.rmtree(cs.HOME, ignore_errors=True)
    cs.warned_unreadable = False
    cs.save(secret=SECRET, folder={"id": "f1", "name": cs.FOLDER, "url": STREAM_URL},
            stream={"access": "token", "refresh": "r1", "client_id": "client", "token_endpoint": STREAM_URL[:-4] + "/token",
                    "expires_at": time.time() + 10**9, "url": STREAM_URL}, **extra)


def reset() -> None:
    STREAM.reset()
    fresh_config()
    cs.SEEN.clear()
    cs.sessions = lambda: []


def signature(body: bytes, secret: str = SECRET, at: float | None = None) -> str:
    stamp = str(int(time.time() if at is None else at))
    return f"t={stamp},v1=" + hmac.new(secret.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()


@contextmanager
def listening():
    server = cs.Listener(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


def post(server, body: bytes, headers: dict | None = None, sign: bool = True):
    sent = dict(headers or {})
    if sign:
        sent.setdefault("X-Stream-Signature", signature(body))
    link = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
    link.request("POST", "/", body=body, headers=sent)
    response = link.getresponse()
    response.read()
    link.close()
    return response


def ring(server, text: str, reply: str | None = "Sent to Claude Code.", interaction: str | None = None):
    message = {"text": text}
    if reply is not None:
        message["reply"] = reply
    if interaction is not None:
        message["interaction_id"] = interaction
    return post(server, json.dumps(message).encode())


def eventually(check, seconds: float = 15.0):
    deadline = time.time() + seconds
    while time.time() < deadline:
        found = check()
        if found:
            return found
        time.sleep(0.05)
    return check()


class Case(unittest.TestCase):
    """Starts each test from a fresh fake setup and keeps what the tool prints, readable as self.printed()."""

    def setUp(self) -> None:
        reset()
        self.out = io.StringIO()
        capture = redirect_stdout(self.out)
        capture.__enter__()
        self.addCleanup(capture.__exit__, None, None, None)

    def printed(self) -> str:
        return self.out.getvalue()


# --- an isolated tmux server ---

def tmux(*arguments: str) -> str:
    inside = os.path.realpath(os.environ.get("TMUX", str(TEMP)).split(",")[0])
    assert os.environ["TMUX_TMPDIR"] == str(TEMP / "tmux") and inside.startswith(os.path.realpath(TEMP)), "tests must stay on their own tmux server"
    ran = subprocess.run(["tmux", "-u", *arguments], capture_output=True, encoding="utf-8", timeout=20)
    assert ran.returncode == 0, (arguments, ran.stderr)
    return ran.stdout


HAVE_TMUX = shutil.which("tmux") is not None
panes = iter(range(10**6))


def open_pane(*command: str, width: int = 100, height: int = 24) -> tuple[str, int]:
    """Run a command in a new pane of the test tmux server. Returns (pane id, the command's process id)."""
    pane, pid = tmux("new-session", "-d", "-s", f"t{next(panes)}", "-x", str(width), "-y", str(height),
                     "-P", "-F", "#{pane_id} #{pane_pid}", *command).split()
    return pane, int(pid)


def shown(pane: str) -> str:
    return tmux("capture-pane", "-p", "-t", pane)


def session_for(pid: int, status: str = "idle", session_id: str = "fake-session") -> dict:
    return {"pid": pid, "sessionId": session_id, "name": "fake", "cwd": str(TEMP), "kind": "interactive",
            "status": status, "startedAt": 1}


class FakeClaude:
    """A pane running the stand-in for Claude Code's prompt, with its list of submitted lines and its transcript."""

    def __init__(self, session_id: str = "fake-session", width: int = 100, delay: float = 0.0) -> None:
        self.submitted = TEMP / f"submitted-{next(panes)}.jsonl"
        self.submitted.write_text("")
        folder = cs.PROJECTS / "-test"
        folder.mkdir(exist_ok=True)
        self.transcript = folder / f"{session_id}.jsonl"
        self.transcript.write_text("")
        self.pane, self.pid = open_pane(sys.executable, FAKE_CLAUDE, str(self.submitted), str(self.transcript), str(delay), width=width)
        self.session = session_for(self.pid, session_id=session_id)
        assert eventually(lambda: cs.PROMPT in shown(self.pane)), shown(self.pane)

    def lines(self) -> list[str]:
        return [json.loads(line) for line in self.submitted.read_text().splitlines()]

    def typed(self) -> str | None:
        return cs.at_prompt(cs.screen(self.pane))


@atexit.register
def clean_up() -> None:
    if HAVE_TMUX:
        subprocess.run(["tmux", "kill-server"], capture_output=True, env={**os.environ, "TMUX_TMPDIR": str(TEMP / "tmux")})
    shutil.rmtree(TEMP, ignore_errors=True)
