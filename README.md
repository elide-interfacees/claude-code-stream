# claude-code-stream

Talk to a running Claude Code session through your [Stream](https://stream.sandbar.com) ring.

- Say **"Claude Code, …"** to your ring.
- Stream answers **"Sent to Claude Code."**
- Your words are typed into the Claude Code session on your computer, like your own keyboard.
- Its answer is saved to a **Claude Code** folder in Stream. Ask **"What did Claude Code say?"** to hear it.

Everything else you say to Stream works as before, and stays with Stream.

`claude-stream` is one Python file with no dependencies. It is a companion tool you run next to Claude
Code, not a Claude Code plugin. It is **example code for developers, not a
supported product**: read it, change it, and fix it for your own setup. See [Limits](#limits).

## Before you begin

- A Stream ring and the Stream app, with **Upstream**. The webhook does not send without it.
- The **Claude Code CLI**, signed in, version 2.1.304 or newer (`claude --version`). The desktop app is not enough.
- **Python 3.10** or newer, and **tmux** (`brew install tmux`).
- A permanent **https address** for your computer: [Tailscale Funnel](https://tailscale.com/kb/1223/funnel)
  or a named Cloudflare Tunnel. Not a quick tunnel (`trycloudflare.com`, free ngrok): its address
  changes on restart and the webhook then fails silently.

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
Treat it like a password; you paste it once in the next step.

### 4. Run it

In the project you want to talk to:

```bash
cd ~/code/my-project
claude-stream
```

That one command:

- signs you in to Stream the first time (approve it in the browser),
- creates the **Claude Code** folder in Stream,
- asks once for the signing secret,
- opens Claude Code in this folder inside tmux, with your ring already connected.

You land in Claude Code. A second tmux window, `ring-log`, shows what the ring sent and what was
saved back (switch with `Ctrl-b n`). Run `claude-stream` again later to come back to the same session.

## Which session hears the ring

One session at a time, and never one you did not choose:

- **`claude-stream`** connects the ring to the Claude Code session it opened, and to nothing else.
  If you restart Claude Code in that same tmux window, the ring follows it.
- **`claude-stream start`** is for a session you started yourself. It reconnects to the session the
  ring was last on if it is still running; otherwise it lists the running sessions and asks.
- **`claude-stream connect <name>`** moves the ring to another session at any time.

Sessions that are not connected never receive anything.

## Try it

Say: **"Claude Code, how many files are in this project?"**

- Stream answers "Sent to Claude Code."
- The bridge prints your words and `typed into my-project`. In the session you see `[ring] Claude Code, how many files…`.
- Claude Code answers in the session, and the bridge prints `saved the answer to "Claude Code"`.

Then say: **"What did Claude Code say?"** Stream reads the answer.

Good to know:

- **Say its name first.** A follow-up right after "Sent to Claude Code." also goes through without the name.
- **Stream decides what is for Claude Code.** The bridge only passes on what Stream answered
  "Sent to Claude Code." to, so a misheard name ("cloud code") still works, and "remind me to call
  mom" never reaches your coding session.
- **Keep talking while it works.** A message sent to a busy session joins the work at its next step.
- **Answers are not spoken on their own.** You ask for them.

## Use a session you started yourself

```bash
claude-stream sessions            # list running Claude Code sessions
claude-stream connect my-project  # by name, list number, or first 4 characters of its ID
claude-stream start               # listen in this terminal
claude-stream status              # the connected session and what happened to the last message
```

Start Claude Code inside tmux (`tmux new -s work`, then `claude -n my-project`) so the bridge can type
into it. Outside tmux it still works, but Claude Code labels each ring message as "sent by another
Claude session" instead of treating it as typed by you.

## Limits

- **Typed words carry your authority.** In tmux, a ring message is the same as you typing it, so
  the session will do what it would do for you. Keep signing on, and connect only sessions you are
  happy to steer by voice.
- **Permission prompts.** The bridge never types into a session that is waiting at a prompt, so
  saying "yes" to the ring approves nothing. That message goes through Claude Code's inbox instead
  and is held until you answer at the keyboard. Start the session in a mode that covers what you
  plan to ask by voice.
- **One attempt, no retry.** Stream sends each interaction once and waits 5 seconds. A message sent
  while your computer is asleep, the bridge is stopped, or no session is connected is lost.
- **Anyone who can post to your address with a valid signature can send that session work.** Keep
  signing on and the secret private.
- **It depends on Claude Code internals** (`claude agents --json`, the session transcript under
  `~/.claude/projects`, and the per-session socket under `/tmp/cc-socks` when not typing). These can change between
  Claude Code releases. Tested with Claude Code 2.1.334.

## Troubleshooting

| What you see | Likely cause | Fix |
| --- | --- | --- |
| Webhook settings show "The TLS connection failed" | The public address is not reachable. On Tailscale, Funnel is off or not allowed by your tailnet policy | Run `tailscale funnel status`; if it says Funnel is not enabled, allow it in the tailnet's access controls |
| Webhook settings show "Could not connect to the host" | The bridge or the tunnel is not running | Start both, then speak again |
| Webhook settings show "returned HTTP 401" | The secret on the computer does not match the phone | Run `claude-stream secret` again |
| The bridge prints nothing | The webhook is off, or Upstream is inactive | Check Settings → Developer → Webhook |
| `not delivered: no Claude Code session is connected` | The session was closed | Run `claude-stream` again |
| `no answer … is it waiting for permission?` | Claude Code is waiting at a prompt | Answer at the keyboard |
| Stream saves your words as a note instead of "Sent to Claude Code." | The folder instruction was changed | Run `claude-stream setup` again |
| The session shows "Not logged in" | Claude Code's sign-in expired | Run `/login` in the session |
| `Waiting for Claude Code to start...` does not go away | Claude Code is at its "trust this folder" question | Answer it in the Claude Code window |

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
- `reply`: what Stream answered. Left out when there was no answer.
- `interaction_id`: unique per interaction. Use it to ignore duplicates.
- `X-Stream-Signature: t=<unix seconds>,v1=<hex>`: the hex is HMAC-SHA256 of `<t>.<raw body>` keyed
  with your signing secret. Check it against the raw body, and reject timestamps more than five
  minutes old.

## Settings

| Variable | Default | What it does |
| --- | --- | --- |
| `PORT` | `8787` | Port the bridge listens on (127.0.0.1 only) |
| `STREAM_FOLDER` | `Claude Code` | The folder name, and the name you say |
| `STREAM_RING_TAG` | `[ring]` | Put in front of what you said, so the session can tell voice from keyboard |
| `STREAM_ANSWER_WAIT` | `900` | Seconds to wait for the session's answer before giving up |
| `CLAUDE_STREAM_HOME` | `~/.claude-stream` | Where the sign-in, secret and connected session are kept (mode 600) |

## License

MIT
