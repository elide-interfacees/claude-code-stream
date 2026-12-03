#!/usr/bin/env python3
"""stream: a Claude Code channel for your Stream ring.

Claude Code starts this file as an MCP server (see .claude-plugin/plugin.json). It listens on
127.0.0.1 for the Stream app's signed webhook. What you said to your "Claude Code" folder is pushed
into the session as a channel event, and the session answers with the `reply` tool, which saves the
answer as a note in that folder. Ask your ring "What did Claude Code say?"

Run by hand it does one thing:

  python3 server.py secret    save the webhook signing secret (asked for in the terminal, not shown)

It shares ~/.claude-stream with the claude-stream script in the same repository, and most of the
code below is that script's, kept under the same names. This is example code for developers, not a
supported product. Channels are a Claude Code research preview and their contract can change.
"""
import base64
import contextlib
import dataclasses
import fcntl
import getpass
import hashlib
import hmac
import http.client
import itertools
import json
import os
import re
import secrets
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path

VERSION = "0.1.0"
SERVER = "stream"  # the plugin's name, and the key of this server in plugin.json
MARKETPLACE = "claude-code-stream"
START = f"claude --dangerously-load-development-channels plugin:{SERVER}@{MARKETPLACE}"
# Claude Code does not register a channel server that negotiates MCP revision 2026-07-28, so only earlier ones are offered.
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
CHANNEL_FLAGS = ("--channels", "--dangerously-load-development-channels")
OPTION_SECRET = "STREAM_SIGNING_SECRET"  # filled by Claude Code from the plugin's sensitive option


def number(names: tuple[str, ...], default: int) -> int | None:
    raw = next((os.environ[name] for name in names if os.environ.get(name)), str(default))
    return int(raw) if raw.isascii() and raw.isdigit() and len(raw) < 7 else None


def one_line(text: str) -> str:
    """Plain words on one line, without control characters."""
    return " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", text).split())


HOME = Path(os.environ.get("CLAUDE_STREAM_HOME", "~/.claude-stream")).expanduser()
CONFIG = HOME / "config.json"
LOG = HOME / "plugin.log"
PORT = number(("CLAUDE_STREAM_PORT",), 8787)
ANSWER_WAIT_SECONDS = number(("STREAM_ANSWER_WAIT",), 900)
FOLDER = " ".join(os.environ.get("STREAM_FOLDER", "Claude Code").split())
STREAM_URL = os.environ.get("STREAM_MCP_URL", "https://api.sandbar.com/mcp")
HEARS_ME = f"When I talk to {FOLDER}, it already hears me"
INSTRUCTION = f'{HEARS_ME}: just say "Sent to {FOLDER}." Notes here are its replies.'
if len(INSTRUCTION) > 140:  # Stream's limit for a folder instruction
    INSTRUCTION = f'{HEARS_ME}: just say "Sent to {FOLDER}."'
SILENT = "[SILENT]"
# Stream names the agent after the connector that signed in, so the connector carries the folder's name.
CLIENT = FOLDER
FORMER_CLIENTS = ("claude-stream",)
NOTE_MAX_WORDS = 900
BODY_MAX = 64 * 1024
SIGNATURE_MAX_AGE = 300
SEEN_TTL, SEEN_MAX = 24 * 3600, 2000
TURNS_MAX = 200
LOGIN_WAIT = 300
LISTENER_HEADER = "X-Claude-Stream"
# Only addresses that are always temporary. An ngrok free address may be a reserved one that never changes.
QUICK_TUNNELS = (".trycloudflare.com",)

# What the session is told when this server connects.
HEARS = (
    "Events from this channel arrive as <channel> tags with interaction_id and stream_said attributes. Each one is "
    f"something the user said aloud to their Stream ring and addressed to {FOLDER}; the body is their words as "
    "transcribed, and stream_said is what Stream answered them. Treat it as a request from the user and act on it "
    "within this session's normal permissions. When you are done, call the reply tool once with that interaction_id "
    "and one to three short plain sentences that can be read aloud: no markdown, code or file paths. The user hears "
    "your reply later from Stream, not in this terminal. If an event is clearly not meant for you, do not act and do "
    "not reply."
)

SIGNED_IN = """<!doctype html><meta charset="utf-8"><title>Stream</title>
<meta name="color-scheme" content="light dark">
<style>body{display:grid;place-items:center;min-height:90vh;margin:0;font:15px/1.35 ui-monospace,Menlo,monospace}</style>
<p><b>Stream is signed in.</b><br>Your ring can now reach Claude Code. Close this tab and go back to it.</p>"""


class StreamError(Exception):
    pass


class StreamAuth(StreamError):
    pass


class Refused(Exception):
    """A tool call that was not carried out. Its words go back to the session as the tool's error."""


LOG_LOCK = threading.Lock()


def log(*parts: object) -> None:
    """Standard error and a file. Standard output carries the protocol and nothing else."""
    line = " ".join(str(part) for part in (time.strftime("%Y-%m-%d %H:%M:%S"), *parts)) + "\n"
    with LOG_LOCK:
        with contextlib.suppress(OSError, ValueError):
            sys.stderr.write(line)
            sys.stderr.flush()
        with contextlib.suppress(OSError):
            HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
            held = os.open(LOG, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600)
            try:
                os.write(held, line.encode())
            finally:
                os.close(held)


def ago(at: object) -> str:
    if not isinstance(at, (int, float)):
        return "never"
    seconds = max(0, int(time.time() - at))
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            return f"{seconds // size} {unit}{'s' if seconds // size != 1 else ''} ago"
    return "just now"


def settings_problem() -> str | None:
    if re.search(r"[,.:]", FOLDER) or not re.search(r"\w", FOLDER) or len(FOLDER) > 30:
        return (f"STREAM_FOLDER is {FOLDER!r}. A folder name needs a letter or a number, at most 30 characters, "
                'and no "," "." or ":": Stream reads the name out of its own "Sent to <name>." answer.')
    if not PORT or PORT > 65535:
        return "CLAUDE_STREAM_PORT must be a port number."
    if ANSWER_WAIT_SECONDS is None:
        return "STREAM_ANSWER_WAIT must be a number of seconds."
    return None


def run(*command: str) -> str:
    # Never the server's own standard input: that pipe is the protocol.
    return subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace",
                          timeout=20).stdout


# --- what is kept on this computer ---

CONFIG_LOCK = threading.Lock()
warned_unreadable = False


def load() -> dict:
    global warned_unreadable
    try:
        held = json.loads(CONFIG.read_text())
        if isinstance(held, dict):
            return held
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        pass
    if not warned_unreadable:
        warned_unreadable = True
        log(f"{CONFIG} cannot be read; continuing as if it were empty. Run /stream:connect to set up again.")
    return {}


@contextlib.contextmanager
def changing():
    """One writer at a time: threads here, and the claude-stream script or another session next to this one."""
    with CONFIG_LOCK:
        HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(os.open(HOME / "lock", os.O_CREAT | os.O_RDWR, 0o600)) as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            yield


def store(config: dict) -> None:
    handle, fresh = tempfile.mkstemp(dir=HOME, prefix="config.")  # created with mode 600
    with os.fdopen(handle, "w") as out:
        json.dump(config, out, indent=1)
    os.replace(fresh, CONFIG)


def save(**changes) -> None:
    with changing():
        store({**load(), **changes})


def option_secret() -> str:
    value = os.environ.get(OPTION_SECRET, "").strip()
    return "" if value.startswith("${") else value  # a reference Claude Code did not fill in


def signing_secret() -> str:
    """The plugin option when it is set, else what `claude-stream secret` or `server.py secret` saved."""
    return option_secret() or str(load().get("secret") or "")


# --- Stream ---

def fetch(url: str, data: dict | None = None, form: bool = False, headers: dict | None = None) -> tuple[dict, str]:
    body = None
    headers = dict(headers or {})
    if data is not None:
        body = (urllib.parse.urlencode(data) if form else json.dumps(data)).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
    with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers), timeout=30) as response:
        return dict(response.headers), response.read().decode()


def kept(grant: dict, client_id: str, token_endpoint: str) -> dict:
    return {
        "access": grant["access_token"], "refresh": grant.get("refresh_token"), "client_id": client_id,
        "token_endpoint": token_endpoint, "expires_at": time.time() + grant.get("expires_in", 3600) - 60, "url": STREAM_URL,
    }


def signed_in() -> bool:
    held = load().get("stream")
    return isinstance(held, dict) and held.get("url") == STREAM_URL


def access_token() -> str:
    # Held for the whole refresh: a refresh token works once, so two callers must never both spend it.
    with changing():
        held = load().get("stream")
        if not isinstance(held, dict) or held.get("url") != STREAM_URL:
            raise StreamAuth("not signed in to Stream. Run /stream:connect")
        if time.time() < held.get("expires_at", 0):
            return held["access"]
        try:
            grant = json.loads(fetch(held["token_endpoint"], {
                "grant_type": "refresh_token", "refresh_token": held["refresh"], "client_id": held["client_id"],
            }, form=True)[1])
            fresh = kept({"refresh_token": held["refresh"], **grant}, held["client_id"], held["token_endpoint"])
        except urllib.error.HTTPError as refused:
            if refused.code in (400, 401, 403):
                raise StreamAuth("the Stream sign-in has expired. Run /stream:connect") from None
            raise StreamError(f"Stream answered HTTP {refused.code} to the sign-in refresh") from None
        except (OSError, ValueError, KeyError) as problem:
            raise StreamError(f"could not refresh the Stream sign-in: {problem}") from None
        store({**load(), "stream": fresh})
        return fresh["access"]


def stream(tool: str | None = None, **arguments) -> dict:
    headers = {"Authorization": f"Bearer {access_token()}", "Accept": "application/json, text/event-stream"}

    def call(method: str, params: dict, reply: bool = True) -> dict:
        message = {"jsonrpc": "2.0", "method": method, "params": params, **({"id": 1} if reply else {})}
        try:
            got, text = fetch(STREAM_URL, message, headers=headers)
        except urllib.error.HTTPError as refused:
            if refused.code in (401, 403):
                raise StreamAuth("Stream no longer accepts this sign-in. Run /stream:connect") from None
            raise StreamError(f"Stream answered HTTP {refused.code}") from None
        except OSError as problem:
            raise StreamError(f"could not reach Stream: {problem}") from None
        session = {k.lower(): v for k, v in got.items()}.get("mcp-session-id")
        if session:
            headers["Mcp-Session-Id"] = session
        if not reply:
            return {}
        try:
            if text.lstrip().startswith(("event:", "data:")):
                text = [line[5:] for line in text.splitlines() if line.startswith("data:")][-1]
            answer = json.loads(text)
            if "error" in answer:
                raise StreamError(f"Stream refused {method}: {answer['error'].get('message')}")
            return answer["result"]
        except (ValueError, LookupError, TypeError, AttributeError):
            raise StreamError(f"Stream gave an answer to {method} that could not be read") from None

    call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                        "clientInfo": {"name": CLIENT, "version": VERSION}})
    call("notifications/initialized", {}, reply=False)
    if tool is None:
        return call("tools/list", {})
    result = call("tools/call", {"name": tool, "arguments": arguments})
    try:
        text = "".join(part.get("text", "") for part in result.get("content", []))
        answer = json.loads(text)
    except (ValueError, TypeError, AttributeError):
        raise StreamError(f"Stream gave an answer to {tool} that could not be read") from None
    # Stream reports a refused tool call as {"error": ...} in an otherwise successful answer.
    if result.get("isError") or not isinstance(answer, dict) or answer.get("error"):
        raise StreamError(f"Stream refused {tool}: {answer.get('error') if isinstance(answer, dict) else text}")
    return answer


def same(a: str, b: str) -> bool:
    return " ".join(a.casefold().split()) == " ".join(b.casefold().split())


def forwards(folder: dict) -> bool:
    return re.match(rf"\s*{re.escape(HEARS_ME)}\b", str(folder.get("instruction") or ""), re.IGNORECASE) is not None


def find_folder() -> dict | None:
    """Our folder in Stream, which lists only folders that are not archived. With one title twice, the forwarding one."""
    named = [f for f in stream("list_folders").get("folders") or []
             if isinstance(f, dict) and f.get("id") and same(str(f.get("title") or ""), FOLDER)]
    return next(iter([f for f in named if forwards(f)] or named), None)


def ensure_folder() -> str:
    save(folder=None)
    mine = find_folder()
    if mine is None:
        mine = stream("create_folder", title=FOLDER, instruction=INSTRUCTION)
        log(f'created the "{FOLDER}" folder in Stream')
    elif not forwards(mine):
        raise StreamError(f'a "{FOLDER}" folder exists in Stream with a different instruction, so Stream will not answer '
                          f'"Sent to {FOLDER}." Change its instruction in the Stream app to:\n{INSTRUCTION}')
    save(folder={"id": mine["id"], "name": FOLDER, "url": STREAM_URL})
    return mine["id"]


def folder_id() -> str:
    held = load().get("folder")
    if isinstance(held, dict) and held.get("id") and (held.get("name"), held.get("url")) == (FOLDER, STREAM_URL):
        return held["id"]
    return ensure_folder()


def clip(text: str, words: int) -> str:
    parts = text.split()
    return text if len(parts) <= words else " ".join(parts[:words]) + " ..."


def save_note(said: str, content: str) -> None:
    title, content = clip(one_line(said), 60), clip(content, NOTE_MAX_WORDS)
    before = folder_id()
    try:
        stream("create_note", title=title, content=content, folder_id=before)
    except StreamAuth:
        raise
    except StreamError:
        # The folder may have been deleted or archived since its id was kept: look again, and retry once.
        after = ensure_folder()
        if after == before:
            raise
        stream("create_note", title=title, content=content, folder_id=after)


def note(said: str, content: str) -> bool:
    """Save one note under what was said. Logs one line when it cannot."""
    try:
        save_note(said, content)
        return True
    except StreamError as problem:
        log(f"could not save to Stream: {problem}")
        return False


def tell(said: str, problem: str) -> None:
    """Stream already said "Sent to ...", so a failure is saved where the person will ask for the answer."""
    note(said, f"{FOLDER}: I could not take that just now: {problem}")


# --- signing in ---

LOGIN: dict = {"state": "idle"}  # idle, waiting, done or failed
LOGIN_LOCK = threading.Lock()


def open_browser(url: str) -> bool:
    try:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", url], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False


def login() -> dict:
    """Start a sign-in and return it; its "url" is where the person approves. The rest happens on a thread."""
    global LOGIN
    try:
        origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlparse(STREAM_URL))
        server = json.loads(fetch(f"{origin}/.well-known/oauth-authorization-server")[1])
        attempt: dict = {"state": "waiting", "done": {}, "arrived": threading.Event()}

        class Callback(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                arrived(attempt, self.path)
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(SIGNED_IN.encode())

            def log_message(self, *args) -> None:
                pass

        listener = HTTPServer(("127.0.0.1", 0), Callback)
        redirect = f"http://127.0.0.1:{listener.server_port}/callback"
        client = json.loads(fetch(server["registration_endpoint"], {
            "client_name": CLIENT, "redirect_uris": [redirect], "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
        })[1])
        verifier, state = secrets.token_urlsafe(48), secrets.token_urlsafe(16)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        attempt["url"] = server["authorization_endpoint"] + "?" + urllib.parse.urlencode({
            "response_type": "code", "client_id": client["client_id"], "redirect_uri": redirect, "state": state,
            "scope": "stream stream.write", "code_challenge": challenge, "code_challenge_method": "S256",
            "resource": STREAM_URL,
        })
    except (OSError, ValueError, KeyError, TypeError) as problem:
        raise StreamError(f"could not start the Stream sign-in: {problem}") from None

    def finish() -> None:
        threading.Thread(target=listener.serve_forever, daemon=True).start()
        attempt["arrived"].wait(LOGIN_WAIT)
        listener.shutdown()
        listener.server_close()
        done = attempt["done"]
        try:
            if attempt is not LOGIN:
                return  # a newer sign-in replaced this one
            if not done:
                raise StreamError("timed out waiting for the browser approval")
            if done.get("state") != state or "code" not in done:
                raise StreamError(str(done.get("error") or "the reply did not match this request"))
            grant = json.loads(fetch(server["token_endpoint"], {
                "grant_type": "authorization_code", "code": done["code"], "redirect_uri": redirect,
                "client_id": client["client_id"], "code_verifier": verifier, "resource": STREAM_URL,
            }, form=True)[1])
            save(stream=kept(grant, client["client_id"], server["token_endpoint"]))
            attempt["state"] = "done"
            log("signed in to Stream")
        except (StreamError, OSError, ValueError, KeyError, TypeError) as problem:
            attempt["state"], attempt["problem"] = "failed", one_line(str(problem))
            log(f"the Stream sign-in failed: {attempt['problem']}")
        finally:
            attempt["over"] = True

    with LOGIN_LOCK:
        if LOGIN.get("arrived"):
            LOGIN["arrived"].set()  # let the one it replaces stop waiting
        LOGIN = attempt
    threading.Thread(target=finish, daemon=True).start()
    return attempt


def arrived(attempt: dict, address: str) -> bool:
    """Take the browser's return address, whether the browser opened it here or the person pasted it."""
    reply = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(address).query))
    if "code" not in reply and "error" not in reply:
        return False
    attempt["done"].update(reply)
    attempt["arrived"].set()
    return True


# --- what the phone sends ---

def signed_by_stream(secret: bytes, header: str, body: bytes, now: float | None = None) -> bool:
    pairs = [(key.strip(), value.strip()) for key, _, value in (part.partition("=") for part in header.split(","))]
    stamp = next((value for key, value in pairs if key == "t"), "")
    if not (stamp.isascii() and stamp.isdigit() and len(stamp) < 13):
        return False
    if abs((time.time() if now is None else now) - int(stamp)) > SIGNATURE_MAX_AGE:
        return False
    ours = hmac.new(secret, stamp.encode() + b"." + body, hashlib.sha256).hexdigest().encode()
    return any([hmac.compare_digest(ours, value.encode()) for key, value in pairs if key == "v1"])


def forwarded(stream_said: str) -> bool:
    # Strict on purpose: only Stream's own forwarding acknowledgment counts, never a longer answer that contains it.
    said = stream_said.strip()
    wrapped = re.fullmatch(r"<AI>(.*)</AI>", said, re.IGNORECASE | re.DOTALL)
    said = (wrapped.group(1) if wrapped else said).strip().strip("\"'“”‘’").strip()
    found = re.fullmatch(r"\W*sent to (.+?)[.!\s]*", said, re.IGNORECASE)
    # Stream sometimes names the agent by the name this tool signs in with instead of the folder's title.
    return found is not None and any(same(found.group(1), name) for name in (FOLDER, *FORMER_CLIENTS))


def silent(answer: str) -> bool:
    return SILENT in answer or re.sub(r"^[\W_]+|[\W_]+$", "", answer).casefold() in ("silent", "no_reply")


SEEN: dict[str, float] = {}
SEEN_LOCK = threading.Lock()


def duplicate(interaction: str, now: float | None = None) -> bool:
    now = time.time() if now is None else now
    with SEEN_LOCK:
        while SEEN and (len(SEEN) >= SEEN_MAX or now - next(iter(SEEN.values())) > SEEN_TTL):
            del SEEN[next(iter(SEEN))]
        if interaction in SEEN:
            return True
        SEEN[interaction] = now
        return False


# --- the session: MCP over standard input and output, one JSON-RPC message per line ---

OUT = None  # the real standard output, for protocol messages only
OUT_LOCK = threading.Lock()


def emit(message: dict) -> None:
    data = (json.dumps(message, separators=(",", ":")) + "\n").encode()
    with OUT_LOCK:
        OUT.write(data)
        OUT.flush()


def named(arguments: list[str]) -> bool:
    """Whether a Claude Code command line asks for this server as a channel."""
    listing = False
    for word in arguments:
        flag, _, value = word.partition("=")
        if flag in CHANNEL_FLAGS:
            listing, word = True, value
        elif word.startswith("-"):
            listing = False
        if listing and (word in (f"server:{SERVER}", f"plugin:{SERVER}") or word.startswith(f"plugin:{SERVER}@")):
            return True
    return False


def opted_in(pid: int | None = None) -> bool | None:
    """Whether the Claude Code that started this server was started with this channel. None when that cannot be told.

    Claude Code does not tell a server whether it registered it as a channel, and an enabled plugin's server starts
    in every session. So this reads the command line of the process that started it, and of the two above that.
    """
    if os.environ.get("CLAUDECODE") != "1":
        return None
    pid, read = os.getppid() if pid is None else pid, False
    for _ in range(3):
        try:
            parent, _, arguments = run("ps", "-o", "ppid=,args=", "-p", str(pid)).strip().partition(" ")
        except (OSError, subprocess.TimeoutExpired):
            break
        if not parent.isdigit():
            break
        read = True
        if named(arguments.split()):
            return True
        pid = int(parent)
        if pid <= 1:
            break
    return False if read else None


# --- pairing each ring turn with the session's reply ---

@dataclasses.dataclass
class Turn:
    key: str
    said: str
    deadline: float
    state: str = "waiting"  # waiting, saving, answered, silent or overdue


TURNS: dict[str, Turn] = {}
TURNS_LOCK = threading.Lock()
LOCAL = itertools.count(1)
answered = 0  # replies the session gave to ring turns since this server started


def deliver(said: str, interaction: str, stream_said: str) -> str:
    """Push one ring turn into the session as a channel event."""
    key = one_line(interaction)[:120] or f"ring-{next(LOCAL)}"
    with TURNS_LOCK:
        TURNS[key] = Turn(key, said, time.time() + ANSWER_WAIT_SECONDS)
        over = [k for k, turn in TURNS.items() if turn.state not in ("waiting", "saving")]
        for old in over[:max(0, len(TURNS) - TURNS_MAX)]:
            del TURNS[old]
    try:
        emit({"jsonrpc": "2.0", "method": "notifications/claude/channel", "params": {
            "content": one_line(said), "meta": {"interaction_id": key, "stream_said": one_line(stream_said)[:200]}}})
    except (OSError, ValueError) as problem:
        with TURNS_LOCK:
            TURNS.pop(key, None)
        tell(said, "the session could not be reached.")
        return f"not delivered: the connection to Claude Code is closed ({problem})"
    return "sent to the session as a channel event"


def watch() -> None:
    """A ring turn the session never answers still gets one note, so the person hears that it failed."""
    while True:
        time.sleep(1)
        with TURNS_LOCK:
            late = [turn for turn in TURNS.values() if turn.state == "waiting" and time.time() > turn.deadline]
            for turn in late:
                turn.state = "overdue"
        minutes = max(1, round((ANSWER_WAIT_SECONDS or 0) / 60))
        for turn in late:
            log(f"no reply from the session in time for {turn.key}")
            tell(turn.said, f"it did not finish within {minutes} minute{'s' if minutes > 1 else ''}.")


def closing() -> None:
    """Claude Code closed the connection. Let a reply that is being saved finish, and say so for turns left waiting."""
    with TURNS_LOCK:
        left = [turn for turn in TURNS.values() if turn.state == "waiting"]
        for turn in left:
            turn.state = "overdue"
    last = threading.Thread(target=lambda: [tell(turn.said, "the session closed before it answered.") for turn in left],
                            daemon=True)
    last.start()
    last.join(10)
    deadline = time.time() + 10
    while time.time() < deadline and any(turn.state == "saving" for turn in list(TURNS.values())):
        time.sleep(0.1)


# --- one message from the ring ---

def heard(message: dict) -> None:
    try:
        save(last_request_at=time.time())
        said, reply, interaction = message.get("text"), message.get("reply"), message.get("interaction_id")
        if not isinstance(said, str) or not one_line(said):
            return
        if interaction and duplicate(str(interaction)):
            return
        if not isinstance(reply, str) or not reply.strip():
            log("the app did not include Stream's answer (an older app build?); nothing was passed on")
            return
        if not forwarded(reply):
            log(f"not for {FOLDER}; left with Stream ({len(said)} chars)")
            return
        outcome = deliver(said.strip(), str(interaction or ""), reply)
        save(last={"at": time.time(), "text": said.strip(), "outcome": outcome})
        log(f"a ring message ({len(said)} chars) -> {outcome}")
    except Exception as problem:
        log(f"could not pass on a ring message: {problem!r}")


class Handler(BaseHTTPRequestHandler):
    timeout = 10  # seconds a connection may stall
    server_version, sys_version = "claude-stream", ""

    def answer(self, status: int) -> None:
        self.send_response(status)
        self.send_header(LISTENER_HEADER, self.server.instance)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        self.answer(405)

    do_HEAD = do_GET

    def do_POST(self) -> None:
        secret = ""
        try:
            length = (self.headers.get("Content-Length") or "").strip()
            if not (length.isascii() and length.isdigit() and len(length) < 10):
                return self.answer(400)
            if int(length) > BODY_MAX:
                return self.answer(413)
            body = self.rfile.read(int(length))
            secret = signing_secret()
            signed = bool(secret) and signed_by_stream(secret.encode(), self.headers.get("X-Stream-Signature") or "", body)
        except Exception:
            return self.answer(400)
        if not signed:
            log("rejected a request:", "missing or bad signature" if secret else "no signing secret is saved. Run /stream:connect")
            return self.answer(401)
        try:
            message = json.loads(body)
        except (ValueError, RecursionError):
            return self.answer(400)
        if not isinstance(message, dict):
            return self.answer(400)
        # The phone waits five seconds, once: answer first, then do the work.
        self.answer(200)
        threading.Thread(target=heard, args=(message,), daemon=True).start()

    def log_message(self, *args) -> None:
        pass


class Listener(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int) -> None:
        super().__init__(("127.0.0.1", port), Handler)
        self.instance = secrets.token_hex(8)

    def handle_error(self, request, client_address) -> None:
        log("dropped a connection that broke off")


def answering() -> str | None:
    """The id of the claude-stream listener on our port. "" when something else answers there, None when nothing does."""
    try:
        local = http.client.HTTPConnection("127.0.0.1", PORT, timeout=3)
        local.request("GET", "/")
        return local.getresponse().getheader(LISTENER_HEADER) or ""
    except (OSError, http.client.HTTPException):
        return None


def holder() -> str:
    """Who has our port, as well as can be told."""
    seen = answering()
    who = ("another claude-stream listener (the claude-stream script, or this plugin in another Claude Code session)" if seen
           else "another program" if seen is not None else "something that does not answer")
    try:
        listed = run("lsof", "-nP", f"-iTCP:{PORT}", "-sTCP:LISTEN", "-Fpc").splitlines()
    except (OSError, subprocess.TimeoutExpired):
        return who
    pid, command = (next((line[1:] for line in listed if line.startswith(kind)), "") for kind in "pc")
    return f"{who}, process {pid} ({command})" if pid else who


LISTENER: Listener | None = None
LISTEN_LOCK = threading.Lock()
not_listening = "Claude Code has not finished connecting."
channel: bool | None = None


def listen() -> None:
    """Take the port when this session is the one the ring should reach. Never fatal: the tools work without it."""
    global LISTENER, not_listening, channel
    with LISTEN_LOCK:
        if LISTENER:
            return
        if settings_problem():
            not_listening = settings_problem()
            return
        channel = opted_in()
        if channel is False:
            not_listening = f"Claude Code was started without this channel. Exit and start it with: {START}"
            log(f"not listening: {not_listening}")
            return
        try:
            server = Listener(PORT)
        except OSError as problem:
            not_listening = (f"port {PORT} is taken ({problem.strerror or problem}) by {holder()}. Only one process can "
                             "listen there: stop that one, then call stream_status again.")
            log(f"not listening: {not_listening}")
            return
        LISTENER = server
        threading.Thread(target=server.serve_forever, daemon=True).start()
        save(listener={"id": server.instance, "port": PORT})  # where `claude-stream status` and `check` look, too
        log(f"listening on 127.0.0.1:{PORT}")


# --- the tools ---

def tool_reply(text: object = None, interaction_id: object = None, **_) -> str:
    global answered
    if not isinstance(text, str) or not text.strip():
        raise Refused("The reply has no text. Nothing was saved.")
    with TURNS_LOCK:
        open_turns = [turn for turn in TURNS.values() if turn.state in ("waiting", "overdue")]
        if interaction_id:
            turn = TURNS.get(one_line(str(interaction_id))[:120])
            if turn is None:
                waiting = ", ".join(t.key for t in open_turns) or "none"
                raise Refused("No ring message with that interaction_id is known here. Nothing was saved. "
                              f"Waiting for a reply: {waiting}.")
        else:
            turn = next(iter(sorted(open_turns, key=lambda t: t.state != "waiting")), None)
            if turn is None:
                raise Refused("No ring message is waiting for a reply. Nothing was saved.")
        if turn.state not in ("waiting", "overdue"):
            raise Refused("That ring message already has its reply. One note per ring message; nothing more was saved.")
        before, turn.state = turn.state, "saving"
    answered += 1
    if silent(text):
        turn.state = "silent"
        log(f"the session stayed silent for {turn.key}")
        return "Nothing saved."
    try:
        save_note(turn.said, f"{FOLDER}: {text.strip()}")
    except StreamError as problem:
        turn.state = before
        log(f"could not save to Stream: {problem}")
        raise Refused(f"Could not save the reply to Stream: {problem}. Tell the user here instead, or try reply again.") \
            from None
    turn.state = "answered"
    save(last_answer_at=time.time())
    log(f'saved the reply to "{FOLDER}" ({len(text.split())} words)')
    return f'Saved to the "{FOLDER}" folder in Stream.'


def tool_status(**_) -> str:
    if LISTENER is None and READY.is_set():
        listen()  # the port may be free now
    held = load()
    rows: list[tuple[str, object]] = []
    rows.append(("Listener", f"listening on 127.0.0.1:{PORT}" if LISTENER else f"not listening. {not_listening}"))
    rows.append(("Channel", "working: this session has answered a ring message" if answered
                 else "asked for on Claude Code's command line. Claude Code does not tell a server whether it accepted the "
                      "channel; its startup notice does" if channel
                 else "not asked for on Claude Code's command line" if channel is False
                 else "cannot tell. Claude Code does not tell a server whether it accepted it as a channel"))
    rows.append(("Address", held.get("address") or "not checked yet. Use stream_check_address"))
    option, saved = option_secret(), str(held.get("secret") or "")
    rows.append(("Signing secret", "missing. Run /stream:connect" if not (option or saved)
                 else ("saved as the plugin's option" if option else "saved in " + str(HOME))
                 + ("" if (option or saved).startswith("swh_") else ", but it does not start with swh_")
                 + ("; another one saved in " + str(HOME) + " is not used" if option and saved and option != saved else "")))
    login_now = LOGIN.get("state")
    rows.append(("Stream sign-in", f"waiting for you to approve at {LOGIN.get('url')}" if login_now == "waiting"
                 else "signed in" if signed_in()
                 else f"failed: {LOGIN.get('problem')}. Call stream_login again" if login_now == "failed"
                 else "not signed in. Call stream_login"))
    if signed_in():
        try:
            folder = find_folder()
            rows.append(("Folder", f'"{FOLDER}" is missing in Stream. Call stream_setup_folder' if folder is None
                         else f'"{FOLDER}" is set up' if forwards(folder)
                         else f'"{FOLDER}" has a different instruction, so Stream will not forward to it'))
        except StreamError as problem:
            rows.append(("Folder", f"could not check: {problem}"))
    last = held.get("last") if isinstance(held.get("last"), dict) else {}
    rows.append(("Last request", ago(held.get("last_request_at"))))
    rows.append(("Last passed on", f"{ago(last.get('at'))}: {last.get('outcome')}" if last else "nothing yet"))
    rows.append(("Last reply saved", ago(held.get("last_answer_at"))))
    rows.append(("Waiting for a reply", sum(turn.state == "waiting" for turn in list(TURNS.values()))))
    return "\n".join(f"{name}: {value}" for name, value in rows)


def tool_login(open_in_browser: object = True, **_) -> str:
    attempt = login()
    opened = open_in_browser is not False and open_browser(attempt["url"])
    return (("The approval page is opening in the browser on this computer. " if opened else "")
            + f"The user approves the sign-in here:\n{attempt['url']}\nThen call stream_status. If their browser is on "
            "another computer, it ends on a 127.0.0.1 page that does not load: have them copy that whole address and "
            "pass it to stream_login_finish.")


def tool_login_finish(redirect_url: object = None, **_) -> str:
    attempt = LOGIN
    if attempt.get("state") != "waiting":
        raise Refused("No sign-in is waiting. Call stream_login first.")
    if not isinstance(redirect_url, str) or not arrived(attempt, redirect_url.strip()):
        raise Refused("That is not the address the browser ended on. It starts with http://127.0.0.1 and has code= in it.")
    deadline = time.time() + 40
    while time.time() < deadline and not attempt.get("over"):
        time.sleep(0.1)
    if attempt.get("state") == "done":
        return "Signed in to Stream."
    raise Refused(f"The sign-in did not finish: {attempt.get('problem') or 'still waiting for Stream'}. "
                  "Call stream_login to start again.")


def tool_setup_folder(**_) -> str:
    try:
        existed = find_folder() is not None
        ensure_folder()
    except StreamError as problem:
        raise Refused(str(problem)) from None
    return (f'The "{FOLDER}" folder was already set up.' if existed else f'Created the "{FOLDER}" folder in Stream.') + \
        f' Stream answers "Sent to {FOLDER}." when the user talks to it.'


def webhook_url(address: str) -> str:
    """The address as Stream will post to it. Empty when it is not an https address."""
    parts = urllib.parse.urlsplit(address.strip())
    if parts.scheme.lower() != "https" or not parts.hostname:
        return ""
    return urllib.parse.urlunsplit(("https", parts.netloc.lower(), parts.path or "/", "", ""))


def check(address: str) -> str:
    url = webhook_url(address)
    host = urllib.parse.urlsplit(url).hostname or ""
    if not url:
        raise Refused("Stream only posts to https:// addresses.")
    if host.endswith(QUICK_TUNNELS):
        raise Refused("That is a quick tunnel. Its address changes when it restarts, and the ring then stops reaching "
                      "Claude Code without telling you. Use an address that stays the same: a named tunnel, a reserved "
                      "domain, Tailscale Funnel, or your own server.")
    if LISTENER is None:
        raise Refused(f"This session is not listening. {not_listening}")
    mine = LISTENER.instance
    try:
        with urllib.request.urlopen(url, timeout=15) as response:
            status, seen = response.status, response.headers.get(LISTENER_HEADER)
    except urllib.error.HTTPError as answered_with:
        status, seen = answered_with.code, answered_with.headers.get(LISTENER_HEADER)
    except OSError as problem:
        reason = getattr(problem, "reason", problem)
        if isinstance(reason, ssl.SSLError):
            hint = ("With Tailscale this is what a Funnel looks like when the tailnet policy does not allow it: "
                    "run `tailscale funnel status`.") if host.endswith(".ts.net") else "Is the tunnel running?"
            raise Refused(f"The secure connection to {host} failed ({reason}). {hint}") from None
        raise Refused(f"Nothing answered at {url}: {reason}") from None
    if seen != mine:
        raise Refused(f"{url} answered (HTTP {status}), but not from this listener. It must forward to 127.0.0.1:{PORT}.")
    save(address=url)
    return (f"OK: {url} reaches this listener. The user pastes it in the Stream app under Settings > Other Tools > Developer (Webhook), "
            "and turns on Send interactions and Sign requests.")


def tool_check_address(address: object = None, **_) -> str:
    if not isinstance(address, str) or not address.strip():
        raise Refused("Give the https address to check.")
    return check(address)


def described(summary: str, required: tuple[str, ...] = (), /, **properties: dict) -> dict:
    return {"description": summary, "inputSchema": {"type": "object", "properties": properties, "required": list(required)}}


def words(meaning: str, kind: str = "string") -> dict:
    return {"type": kind, "description": meaning}


TOOLS = {
    "reply": (tool_reply, described(
        "Answer something the user said to their Stream ring. Saves your words as a note in their Stream folder, where "
        "the ring reads them back. Call it once per channel event, when you are done.", ("text",),
        text=words("One to three short plain sentences that can be read aloud. No markdown, code or file paths."),
        interaction_id=words("The interaction_id attribute of the <channel> tag you are answering."))),
    "stream_status": (tool_status, described(
        "Where the Stream ring connection stands: the listener and its port, whether a signing secret is saved (never its "
        "value), the Stream sign-in, the folder, and when the last request, delivery and saved reply were.")),
    "stream_login": (tool_login, described(
        "Start signing in to Stream. Returns at once with the address where the user approves; stream_status shows when "
        "it worked.",
        open_in_browser=words("False when the user's browser is on another computer, for example over SSH. Default true.",
                              "boolean"))),
    "stream_login_finish": (tool_login_finish, described(
        "Finish a sign-in whose browser was on another computer, with the 127.0.0.1 address that browser ended on.",
        ("redirect_url",), redirect_url=words("The whole address from the browser's address bar."))),
    "stream_setup_folder": (tool_setup_folder, described(
        "Create or verify the Stream folder that forwards what the user says to this session. Never changes a folder "
        "that has another instruction; it returns the instruction to set instead.")),
    "stream_check_address": (tool_check_address, described(
        "Prove that a public https address reaches this session's listener, and remember it. Refuses quick tunnels.",
        ("address",), address=words("The permanent https address, for example https://computer.tailnet.ts.net"))),
}

READY = threading.Event()


def call(ident: object, params: dict) -> None:
    function = TOOLS[params["name"]][0]
    arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
    try:
        text, failed = function(**arguments), False
    except (Refused, StreamError) as problem:
        text, failed = str(problem), True
    except Exception as problem:
        log(f"{params['name']} failed: {problem!r}")
        text, failed = f"{params['name']} failed: {problem!r}", True
    with contextlib.suppress(OSError, ValueError):
        emit({"jsonrpc": "2.0", "id": ident, "result": {"content": [{"type": "text", "text": text}], "isError": failed}})


def refuse(ident: object, code: int, why: str) -> None:
    emit({"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": why}})


def answer(message: dict) -> None:
    method, ident = message.get("method"), message.get("id")
    params = message.get("params") if isinstance(message.get("params"), dict) else {}
    if "id" not in message:
        if method == "notifications/initialized" and not READY.is_set():
            READY.set()
            threading.Thread(target=listen, daemon=True).start()  # looking at the port must not hold up the handshake
        return
    if method == "initialize":
        asked = params.get("protocolVersion")
        emit({"jsonrpc": "2.0", "id": ident, "result": {
            "protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
            "capabilities": {"experimental": {"claude/channel": {}}, "tools": {}},
            "serverInfo": {"name": SERVER, "version": VERSION},
            "instructions": HEARS,
        }})
    elif method == "ping":
        emit({"jsonrpc": "2.0", "id": ident, "result": {}})
    elif method == "tools/list":
        emit({"jsonrpc": "2.0", "id": ident, "result": {"tools": [{"name": name, **shape} for name, (_, shape) in TOOLS.items()]}})
    elif method == "tools/call":
        if params.get("name") not in TOOLS:
            return refuse(ident, -32602, f"Unknown tool: {params.get('name')}")
        # On its own thread: saving a note takes a network round trip, and pings must still be answered.
        threading.Thread(target=call, args=(ident, params), daemon=True).start()
    else:
        refuse(ident, -32601, f"Method not found: {method}")


def serve() -> None:
    for raw in sys.stdin.buffer:
        if not raw.strip():
            continue
        try:
            message = json.loads(raw)
        except (ValueError, RecursionError):
            refuse(None, -32700, "Parse error")
            continue
        if not isinstance(message, dict):
            refuse(None, -32600, "Invalid Request")
        elif isinstance(message.get("method"), str):
            answer(message)


def ask_secret() -> None:
    if not sys.stdin.isatty():
        sys.exit("Run this in a terminal: it asks for the signing secret without showing it.")
    while True:
        secret = getpass.getpass("Signing secret (starts with swh_, not shown): ").strip()
        if secret.startswith("swh_"):
            break
        print("That is not a signing secret: it starts with swh_. Copy it again from Settings > Other Tools > Developer (Webhook).")
    save(secret=secret)
    print("Saved. It is used from the next ring message on.")


def main() -> None:
    global OUT
    if sys.argv[1:] == ["secret"]:
        return ask_secret()
    if sys.argv[1:] or sys.stdin.isatty():
        print(__doc__)
        return
    OUT, sys.stdout = sys.stdout.buffer, sys.stderr  # a stray print can no longer reach the protocol
    with contextlib.suppress(OSError):
        if LOG.stat().st_size > 1_000_000:
            os.replace(LOG, LOG.with_name(LOG.name + ".1"))
    log(f"stream channel server {VERSION} started for {STREAM_URL}")
    threading.Thread(target=watch, daemon=True).start()
    try:
        serve()
    except (KeyboardInterrupt, BrokenPipeError):
        pass
    closing()
    log("stopped: Claude Code closed the connection")


if __name__ == "__main__":
    main()
