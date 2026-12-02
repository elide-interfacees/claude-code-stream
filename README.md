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

### 1. Install and sign in

```bash
curl -fsSL https://raw.githubusercontent.com/elide-interfacees/claude-code-stream/main/claude-stream -o ~/.local/bin/claude-stream
chmod +x ~/.local/bin/claude-stream

claude-stream login   # opens the Stream sign-in page; approve it in the browser
claude-stream setup   # creates the "Claude Code" folder in Stream
```

The folder tells Stream that words addressed to Claude Code are not for it to answer or save, and
that notes in the folder are Claude Code's replies.

### 2. Pick a Claude Code session

Open Claude Code **inside tmux**, in the project you want to talk to, and name the session:

```bash
cd ~/code/my-project
tmux new -s my-project        # then, inside tmux:
claude -n my-project
```

tmux is what lets the bridge type into the session for you. Without it the bridge still works, but
Claude Code labels each ring message as "sent by another Claude session" instead of treating it as
typed by you.

In another terminal, connect the ring to it:

```bash
claude-stream sessions            # list running Claude Code sessions
claude-stream connect my-project  # by name, list number, or first 4 characters of its ID
```

The session gets a one-time note that it is now on your ring, and that lines starting with `[ring]`
are things you said aloud. Sessions you have not connected never receive anything.

### 3. Give your computer a permanent address

With Tailscale installed and signed in:

```bash
tailscale funnel --bg 8787
```

It prints an address like `https://your-computer.your-tailnet.ts.net`. That is your webhook URL.

### 4. Turn on the webhook in Stream

1. In the Stream app, open **Settings → Developer → Webhook**.
2. Paste the address from step 3 and turn on **Send interactions**.
3. Turn on **Sign requests**. The app shows a signing secret that starts with `swh_`. Treat it like a password.
4. On your computer, save the secret and start the bridge:

```bash
claude-stream secret   # paste the secret; it is not shown or kept in shell history
claude-stream start
```

Leave `claude-stream start` running. To keep it running after you close the terminal, run it as a
launchd or systemd service.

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

## Switch sessions

```bash
claude-stream connect other-project
claude-stream status   # the connected session and what happened to the last message
```

The ring talks to one session at a time. There is nothing to restart.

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
| `not delivered: the connected session is not running` | The session was closed | Open Claude Code and run `claude-stream connect` |
| `no answer … is it waiting for permission?` | Claude Code is waiting at a prompt | Answer at the keyboard |
| Stream saves your words as a note instead of "Sent to Claude Code." | The folder instruction was changed | Run `claude-stream setup` again |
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
