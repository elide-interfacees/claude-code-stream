# claude-code-stream

Talk to a running Claude Code session through your [Stream](https://stream.sandbar.com) ring.

- Say **"Claude Code, …"** to your ring.
- Stream answers **"Sent to Claude Code."**
- Your words are typed into the Claude Code session on your computer, like your own keyboard.
- Its answer is saved to a **Claude Code** folder in Stream. Ask **"What did Claude Code say?"** to hear it.

Everything else you say to Stream stays with Stream.

`claude-stream` is one Python file with no dependencies. It is a companion tool you run next to
Claude Code. It is **not a Claude Code plugin**, and it is **example code for developers, not a
supported product**: read it, change it, and fix it for your own setup. Read
[What it does on your computer](#what-it-does-on-your-computer) and [Limits](#limits) before you use it.

## Before you begin

- A Stream ring and the Stream app, with **Upstream**. The webhook does not send without it.
- The **Claude Code CLI**, signed in (`claude --version`). Tested with 2.1.334. The desktop app is not enough.
- **Python 3.10** or newer, and **tmux 3.0** or newer (`brew install tmux`). Tested on macOS with tmux 3.6a.
- A permanent **https address** for your computer: [Tailscale Funnel](https://tailscale.com/kb/1223/funnel)
  or a named Cloudflare Tunnel. Not a quick tunnel (`trycloudflare.com`, free ngrok): its address
  changes on restart and the webhook then fails without telling you.

## Set up

### 1. Install

```bash
curl -fsSL https://raw.githubusercontent.com/elide-interfacees/claude-code-stream/main/claude-stream -o ~/.local/bin/claude-stream
chmod +x ~/.local/bin/claude-stream
```

### 2. Give your computer a permanent address

With Tailscale installed and signed in:

```bash
tailscale funnel --bg 8787
```

It prints an address like `https://your-computer.your-tailnet.ts.net`. That is your webhook URL.

### 3. Turn on the webhook in Stream

In the Stream app, open **Settings → Developer → Webhook**. Paste the address, then turn on
**Send interactions** and **Sign requests**. The app shows a signing secret that starts with `swh_`.
Treat it like a password. You paste it once in the next step.

### 4. Run it

In the project you want to talk to:

```bash
cd ~/code/my-project
claude-stream
```

That one command:

- signs you in to Stream the first time (approve it in the browser),
- creates the **Claude Code** folder in Stream,
- asks for the signing secret until it gets one that starts with `swh_`,
- opens Claude Code in this folder inside tmux, with your ring connected to it.

You land in Claude Code, in a tmux session named `ring-<folder>`. A second window, `ring-log`, runs
the listener and shows what the ring sent and what was saved (switch with `Ctrl-b n`). Run
`claude-stream` again later to come back; it reopens whichever of the two windows is missing. If
you are already inside tmux, it opens the two windows in the tmux session you are in.

### 5. Check the address

```bash
claude-stream check https://your-computer.your-tailnet.ts.net
```

It requests the address once and looks for this listener's own mark in the answer. It tells you
when the secure connection fails, when something else answers, and when the address is a quick tunnel.

## Try it

Say: **"Claude Code, how many files are in this project?"**

- Stream answers "Sent to Claude Code."
- The `ring-log` window prints your words and `-> typed into my-project`. In the session you see
  `[ring] Claude Code, how many files…`.
- Claude Code answers in the session, and `ring-log` prints `saved the answer to "Claude Code"`.

Then say: **"What did Claude Code say?"** Stream reads the answer.

Good to know:

- **Stream decides what is for Claude Code.** The tool passes on only what Stream answered exactly
  "Sent to Claude Code." to. "Remind me to call mom" never reaches your coding session.
- **You can speak again while it works.** Claude Code takes the new message at its next step. The
  final answer is then saved under the later message. The earlier one keeps only what the session
  had said up to then, which may be nothing.
- **Only the final message of that turn is saved.** What the session says later on its own, for
  example when a background task finishes, is not.
- **Answers are not spoken on their own.** You ask for them.
- **When it could not be done, the folder says so.** If no session is connected, the session could
  not be reached, it is waiting at a permission prompt, or no answer came in time, a short note is
  saved instead, for example "Claude Code: I could not take that just now: no session is connected."

`claude-stream status` shows the listener, the secret, the folder, the connected session and whether
it would be typed into right now, and the times of the last request, delivery and saved answer.

## Which session hears the ring

One session at a time, and never one you did not choose:

- **`claude-stream`** connects the ring to the Claude Code session it opened, and to nothing else.
  If Claude Code is restarted or cleared in that same tmux pane, on the same tmux server and in the
  same folder, the ring follows it there.
- **`claude-stream start`** is for a session you started yourself. It reconnects to the session the
  ring was last on if it is still running. Otherwise it lists the running sessions and asks. Without
  a terminal to ask in, it prints what to do and keeps listening.
- **`claude-stream connect <name>`** moves the ring to another session at any time.

Sessions that are not connected never receive anything.

## Use a session you started yourself

```bash
claude-stream sessions            # list running Claude Code sessions
claude-stream connect my-project  # by name, else list number, else the first 4+ characters of its ID
claude-stream start               # listen in this terminal
claude-stream status
```

Start Claude Code inside tmux (`tmux new -s work`, then `claude -n my-project`) so the tool can type
into it. Outside tmux it still works, but through Claude Code's inbox: Claude Code then presents each
ring message as sent by another Claude session, not as typed by you.

## What it does on your computer

**It stores**, in `~/.claude-stream` (folder mode 700, `config.json` mode 600):

- your Stream sign-in tokens and your webhook signing secret,
- the id of the Stream folder, the id of the connected session, and the tmux pane when the tool opened it,
- the address you checked, and the listener's id and port,
- the last message it passed on (your words and what happened to them) and three timestamps.

**It listens** on `127.0.0.1:8787` only. Your tunnel is what makes that reachable from outside.

**It reads:**

- `claude agents --json`, to find sessions and their state,
- the connected session's transcript, `~/.claude/projects/*/<session id>.jsonl`, from the moment of each ring message, to find the answer,
- the screen of the connected session's tmux pane, to check the prompt before typing,
- `ps`, to learn which terminal the session runs on.

**It types** into the connected session's tmux pane: one introduction line when it connects, then one
line per ring message, `[ring] <your words>`, followed by Enter. Control characters are removed and
the line always starts with the tag, so your words cannot begin a slash command, a `!` shell line or a
`#` memory note. When it cannot type, it writes to the session's inbox socket, `/tmp/cc-socks/<pid>.sock`.

**What leaves your computer:** the final message of each ring turn, cut to 900 words, is saved as a
note in your Stream account, titled with what you said. So are the short failure notes. A session's
answer can contain code, file paths or secrets it printed; it goes where your Stream notes go.

**The Stream calls it makes:** the sign-in (OAuth discovery, client registration, token and
refresh), and three tools on Stream's MCP endpoint: `list_folders`, `create_folder` and `create_note`.
`claude-stream check` requests your own public address once.

## Disconnect

1. In the Stream app, turn the webhook off under **Settings → Developer → Webhook**.
2. Stop the listener: `tmux kill-session -t =ring-<folder>`, or Ctrl-C where `claude-stream start` runs.
3. Delete the **Claude Code** folder in the Stream app, or clear its instruction. Otherwise Stream
   keeps answering "Sent to Claude Code." to words that now go nowhere.
4. Remove what the tool stored: `rm -rf ~/.claude-stream`.
5. Stop the tunnel. With Tailscale: `tailscale funnel reset`, which turns off every Funnel on this computer.

## Limits

- **Typed words carry your authority.** A typed ring message is the same as you typing it, so the
  session does what it would do for you. Connect only sessions you are happy to steer by voice, and
  start them in a permission mode that fits.
- **When it types.** Only when all of this holds, checked just before pasting and again after
  pasting, before Enter:
  - `claude agents --json`, asked at that moment, lists the session as `idle` or `busy`. Never
    `waiting`, `shell`, anything else, or not listed.
  - The session's process runs on a pane of the tmux server the tool uses, and is in that
    terminal's foreground process group.
  - The pane is not in copy mode.
  - The cursor is in Claude Code's prompt box, and the box is empty. Dim placeholder text does not count.
  - After pasting, the box holds exactly the pasted words (for long lines, Claude Code's
    `[Pasted text #1]` marker alone). If not, the tool presses Ctrl-U to remove what it pasted and does
    not press Enter. Keys you typed in that half second are removed with it.

  Otherwise the message goes through Claude Code's inbox, and `ring-log` prints why. Deliveries
  happen one at a time.
- **What those checks cannot see.** They read the screen as Claude Code 2.1.334 draws it; another
  version or theme may make the tool always use the inbox. A program Claude Code itself starts in
  the same terminal, such as an external editor, is in the same foreground group; then only the
  prompt-box check stops typing. Between the last check and Enter there are a few milliseconds.
- **Permission prompts.** The tool never types into a session that is waiting at a prompt, so saying
  "yes" to the ring cannot answer it. The message goes to the inbox, and a note says the session is
  waiting for you.
- **It keys on Stream's English acknowledgment.** A message is passed on only when Stream's reply is
  "Sent to Claude Code." and nothing more (letter case, spacing and quotes aside). A reworded or
  translated acknowledgment, or an app build that does not send the reply, passes nothing on.
- **Folder names** (`STREAM_FOLDER`) cannot contain `,` `.` or `:`, need a letter or a number, and
  have at most 30 characters.
- **One attempt, no retry.** Stream sends each interaction once and waits 5 seconds. A message sent
  while your computer is asleep or the listener is stopped is lost.
- **Anyone who can post to your address with a valid signature can send that session work.** Keep
  **Sign requests** on and the secret private. Requests over 64 KB, unsigned requests, and signatures
  older than five minutes are refused.
- **It depends on Claude Code internals**: `claude agents --json`, the look of the prompt, the
  transcript format under `~/.claude/projects`, and the inbox socket under `/tmp/cc-socks`. These can
  change in any Claude Code release.

## Troubleshooting

| What you see | Likely cause | Fix |
| --- | --- | --- |
| The app or `check` says the TLS or secure connection failed | Tailscale Funnel is off, or the tailnet policy does not allow it | Run `tailscale funnel status`; allow Funnel for this computer in the tailnet's access controls |
| `check` says something answered, but not this listener | The address forwards to another port or program | Point the tunnel at `127.0.0.1:8787` |
| Webhook settings show "Could not connect to the host" | The listener or the tunnel is not running | Start both, then speak again |
| Webhook settings show "returned HTTP 401"; `ring-log` prints `rejected a request` | The secret on the computer does not match the phone | Run `claude-stream secret` |
| You think the secret leaked | | Press **Regenerate** in the app's webhook settings, then run `claude-stream secret` |
| `ring-log` prints nothing | The webhook is off, or Upstream is inactive | Check **Settings → Developer → Webhook** |
| `the app did not include Stream's answer` | An older app build | Update the Stream app |
| `not delivered: no Claude Code session is connected` | The session was closed | Run `claude-stream` again, or `claude-stream connect <name>` |
| `sent to … through the inbox, because …` | A typing check did not hold; the reason is printed | Empty the prompt, leave copy mode, or answer the prompt at the keyboard |
| `no answer from … in time` | Claude Code is waiting at a prompt, or the work took longer than `STREAM_ANSWER_WAIT` | Answer at the keyboard |
| `the Stream sign-in has expired` or `Stream no longer accepts this sign-in` | Stream asks you to approve again after a long time | Run `claude-stream login` |
| Signing in over SSH: the browser ends on a `127.0.0.1` page that does not load | The sign-in finishes on the computer that runs `claude-stream`, not the one with the browser | Copy that `127.0.0.1` address and run `curl '<address>'` in a second SSH session on that computer |
| Stream saves your words as a note and does not say "Sent to Claude Code." | The folder is missing or its instruction was changed | Run `claude-stream setup`. It creates a missing folder, or prints the instruction to set in the app |
| `Waiting for Claude Code to start in the other window` does not go away | Claude Code is asking whether you trust this folder | Answer it in the Claude Code window |
| `Cannot listen on 127.0.0.1:8787` | Another `claude-stream` or another program has the port | Stop it, or set `CLAUDE_STREAM_PORT` |
| The session shows "Not logged in" | Claude Code's sign-in expired | Run `/login` in the session |

## What Stream sends

One https POST per thing you say, after Stream finishes answering.

```json
{
  "interaction_id": "...",
  "reply": "Sent to Claude Code.",
  "text": "Claude Code, run the tests"
}
```

- `text`: what you said, as transcribed.
- `reply`: what Stream answered. Without it, nothing is passed on.
- `interaction_id`: unique per interaction. A repeated id is ignored for 24 hours.
- `X-Stream-Signature: t=<unix seconds>,v1=<hex>`: the hex is HMAC-SHA256 of `<t>.<raw body>` keyed
  with your signing secret.

The listener answers at once with an empty reply, then does the work.

## Settings

| Variable | Default | What it does |
| --- | --- | --- |
| `CLAUDE_STREAM_PORT` | `8787` | Port the listener uses, on 127.0.0.1 only. `PORT` is read when this is not set |
| `STREAM_FOLDER` | `Claude Code` | The folder name, and the name you say |
| `STREAM_RING_TAG` | `[ring]` | Put in front of what you said, so the session can tell voice from keyboard. Leading `/`, `!` and `#` are dropped; empty means `[ring]` |
| `STREAM_ANSWER_WAIT` | `900` | Seconds to wait for the session's answer before saving a note that none came |
| `STREAM_MCP_URL` | `https://api.sandbar.com/mcp` | Stream's endpoint |
| `CLAUDE_STREAM_HOME` | `~/.claude-stream` | Where the sign-in, secret and connected session are kept |

`claude-stream` passes these on to the listener it starts in the `ring-log` window.

## Tests

```bash
python3 -m unittest discover -s tests
```

The tests use their own tmux server, their own home folder and a stand-in for Stream. They never
touch your tmux, your Claude Code sessions or your Stream account. `tests/fake_claude.py` is a
stand-in for Claude Code's prompt, not Claude Code.

## License

MIT
