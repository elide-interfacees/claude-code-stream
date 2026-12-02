#!/usr/bin/env python3
"""A stand-in for Claude Code's prompt, for tests of typing. Not Claude Code.

It draws the prompt box the way Claude Code 2.1.334 does (a rule, "❯" and what is typed, a rule, with a
dim placeholder while empty and the terminal cursor at the caret), collapses a long paste into a
"[Pasted text #1]" marker, clears one row per Ctrl-U, and on Enter writes the submitted line to a file
and a user entry plus a two-part final answer to a transcript, in the shape Claude Code records them.

  fake_claude.py <submitted.jsonl> <transcript.jsonl> [seconds before answering]
"""
import json
import os
import shutil
import sys
import termios
import time
import tty

submitted, transcript, delay = sys.argv[1], sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else 0.0
draft, pastes, turns = "", {}, 0
PASTE_ON, PASTE_OFF = "\x1b[200~", "\x1b[201~"


def rows() -> list[str]:
    width = shutil.get_terminal_size().columns - 2
    return [draft[at:at + width] for at in range(0, len(draft), width)] or [""]


def draw() -> None:
    width, shown = shutil.get_terminal_size().columns, rows()
    out = ["\x1b[H\x1b[2J", "⏺ earlier output\r\n", "\r\n", "\x1b[38;5;244m" + "─" * (width - 7) + " fake ─\x1b[39m\r\n"]
    out.append("❯ " + shown[0] + "\r\n" if draft else '❯ \x1b[2mTry "fix the tests"\x1b[0m\r\n')
    out += ["  " + row + "\r\n" for row in shown[1:]]
    out += ["\x1b[38;5;244m" + "─" * width + "\x1b[39m\r\n", "  ? for shortcuts"]
    out.append(f"\x1b[{3 + len(shown)};{3 + len(shown[-1])}H")
    os.write(1, "".join(out).encode())


def record(entry: dict) -> None:
    with open(transcript, "a") as out:
        out.write(json.dumps({"sessionId": "fake", "isSidechain": False, **entry}) + "\n")


def submit() -> None:
    global draft, turns
    line = draft
    for marker, text in pastes.items():
        line = line.replace(marker, text)
    draft, turns = "", turns + 1
    with open(submitted, "a") as out:
        out.write(json.dumps(line) + "\n")
    record({"type": "user", "origin": {"kind": "human"}, "promptSource": "typed", "message": {"role": "user", "content": line}})
    time.sleep(delay)
    final = {"id": f"msg_{turns}", "role": "assistant", "stop_reason": "end_turn"}
    record({"type": "assistant", "message": {**final, "content": [{"type": "thinking", "thinking": "..."}]}})
    record({"type": "assistant", "message": {**final, "content": [{"type": "text", "text": f"answer to: {line}"}]}})


def take(keys: str) -> None:
    global draft
    while keys:
        if keys.startswith(PASTE_ON):
            pasted, _, keys = keys[len(PASTE_ON):].partition(PASTE_OFF)
            if len(pasted) > 800:
                marker = f"[Pasted text #{len(pastes) + 1}]"
                pastes[marker] = pasted
                pasted = marker
            draft += pasted
        elif keys[0] == "\r":
            keys = keys[1:]
            submit()
        elif keys[0] == "\x15":
            keys, draft = keys[1:], "".join(rows()[:-1])
        elif keys[0] == "\x7f":
            keys, draft = keys[1:], draft[:-1]
        elif keys[0] == "\x1b":
            keys = keys[3:] if keys[1:2] == "[" else keys[2:]
        else:
            draft, keys = draft + (keys[0] if keys[0] >= " " else ""), keys[1:]


before = termios.tcgetattr(0)
tty.setraw(0)
os.write(1, b"\x1b[?2004h")
try:
    while True:
        draw()
        read = os.read(0, 65536).decode(errors="replace")
        if not read or "\x04" in read:
            break
        while PASTE_ON in read and PASTE_OFF not in read:
            read += os.read(0, 65536).decode(errors="replace")
        take(read)
finally:
    os.write(1, b"\x1b[?2004l")
    termios.tcsetattr(0, termios.TCSADRAIN, before)
