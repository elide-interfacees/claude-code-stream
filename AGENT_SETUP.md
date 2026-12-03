# Set up Stream with Claude Code: instructions for an AI agent

You are an AI coding agent (Claude Code or similar) running on a person's computer. They asked you to
connect their [Stream](https://stream.sandbar.com) ring to Claude Code. Follow this file from top to
bottom. Do the steps marked **You** yourself. Hand the steps marked **Person** to them, one at a time,
and wait for them to say it is done before you continue.

When you finish, the person can say "Claude Code, …" to their ring, a Claude Code session on this
computer acts on it, and the answer is saved back to Stream so they can ask "What did Claude Code say?"

## Rules for you

1. **Never ask for, read, print or store the webhook signing secret.** It starts with `swh_`. The
   person types it into their own terminal. If they paste it into this chat, tell them to regenerate
   it in the Stream app (Settings → Developer → Webhook → Regenerate) and do not use the pasted value.
2. **Do not read or list anything in `~/.claude-stream/`.** It holds their Stream sign-in and the
   secret. Use `claude-stream status` to see state.
3. **Do not run bare `claude-stream` or `claude-stream start` yourself.** They open an interactive
   session and take over the terminal. Those are the person's to run.
4. **Ask before changing anything outside this setup:** installing packages, turning on Tailscale
   Funnel, or editing shell profiles. Say what you will run and why, then wait for a yes.
5. **Do not change tailnet policy, firewall rules or Stream settings on their behalf.** Tell them
   what to change and where.
6. Stop and tell the person plainly when a step fails. Do not work around a failed check.

## Step 1 (You): check what is already there

Run these and note the results:

```bash
claude --version
python3 --version
tmux -V
command -v claude-stream && claude-stream status
command -v tailscale || ls /Applications/Tailscale.app/Contents/MacOS/Tailscale
```

Needed: the Claude Code CLI (signed in), Python 3.10 or newer, tmux 3.0 or newer, and a way to give
this computer a permanent public https address (Tailscale Funnel or a named Cloudflare Tunnel).

- If tmux is missing, offer `brew install tmux` (macOS) or the system package manager.
- If the person only has the Claude desktop app, stop: this needs the CLI.
- If `claude-stream status` already shows everything set up, skip to Step 7.

Also tell the person the two things only they can check: their Stream app must have **Upstream**, and
the app should be up to date.

## Step 2 (You): install claude-stream

```bash
mkdir -p ~/.local/bin
curl -fsSL https://raw.githubusercontent.com/elide-interfacees/claude-code-stream/main/claude-stream -o ~/.local/bin/claude-stream
chmod +x ~/.local/bin/claude-stream
claude-stream help
```

If `claude-stream` is not found afterwards, `~/.local/bin` is not on their PATH. Tell them, and offer
the line to add to their shell profile. Do not edit the profile without a yes.

It is one Python file with no dependencies. The person may want to read it first; that is reasonable,
and the repository's README explains what it does on their computer.

## Step 3 (You, with a yes): a permanent public address

The Stream app on their phone must be able to reach this computer over https at an address that
does not change.

First look for one that already exists:

```bash
tailscale funnel status
```

On macOS the command may be `/Applications/Tailscale.app/Contents/MacOS/Tailscale`.

- If a Funnel already forwards to a local port, use that address and that port. Set
  `CLAUDE_STREAM_PORT` to that port in every later command.
- If there is none and Tailscale is installed and signed in, ask, then run
  `tailscale funnel --bg 8787`. It prints an address like `https://<computer>.<tailnet>.ts.net`.
- If it answers **"Funnel is not enabled on your tailnet"**, stop. An admin of their tailnet has to
  allow Funnel in the access controls. Give them the link the command printed. Do not try to change
  the policy.
- Do **not** use a quick tunnel (`trycloudflare.com`, free ngrok). Its address changes on restart
  and the ring then fails silently.

Write the address down for Step 5 and Step 6.

## Step 4 (Person): sign in to Stream and create the folder

Ask the person to run this in their own terminal:

```bash
claude-stream login
```

It opens Stream's approval page in a browser on this computer, and they approve it there. If they
are connected over SSH, it also prints the link: they open it on their own computer, approve, and
paste the `127.0.0.1` address their browser lands on (a page that will not load) back into
`claude-stream login`. That address works once. It is not the signing secret, but it should still go
into their terminal, not into this chat.

Then you can run:

```bash
claude-stream setup
```

It creates a folder named **Claude Code** in their Stream account, with an instruction that tells
Stream to forward what they say to Claude Code instead of saving it. If a folder with that name
already exists with a different instruction, the command prints the text to set. Pass that on; do
not try to overwrite it.

## Step 5 (Person): turn on the webhook in the Stream app

Tell the person, in these words:

1. Open the Stream app → **Settings → Developer → Webhook**.
2. Paste this address: `<the address from Step 3>`
3. Turn on **Send interactions**.
4. Turn on **Sign requests**. The app shows a secret that starts with `swh_`. Tap **Copy**.
5. In a terminal on this computer, run `claude-stream secret` and paste the secret at its prompt.
   Not here in the chat.

Wait until they say it is done. Then run `claude-stream status` and confirm it reports the secret as
saved. It never prints the value.

## Step 6 (Person, then You): start it and check the address

Ask the person to run this in a terminal, in the project they want to talk to:

```bash
cd <their project>
claude-stream
```

It opens Claude Code inside tmux with the ring connected, and runs the listener in a second tmux
window. If Claude Code asks whether to trust the folder, that is their decision to make.

Once they say it is open, run:

```bash
claude-stream check <the address from Step 3>
claude-stream status
```

`check` must say the address reaches this listener. What its failures mean:

| It says | Meaning | Tell the person |
| --- | --- | --- |
| the secure connection failed | Nothing public is reaching this computer. On Tailscale, Funnel is off or not allowed | Check `tailscale funnel status`, and the tailnet's access controls |
| something else answered | The address reaches a different program | The Funnel forwards to another port; match it with `CLAUDE_STREAM_PORT` |
| quick tunnel refused | The address will change on restart | Use Tailscale Funnel or a named tunnel |

## Step 7 (Person): try it

Ask them to say to their ring: **"Claude Code, can you hear me?"**

- Stream should answer **"Sent to Claude Code."**
- In the session, a line starting with `[ring]` appears and Claude Code answers.
- Then they say **"What did Claude Code say?"** and Stream reads the answer.

Run `claude-stream status` after they try. It shows the last request, whether it was passed on, and
whether an answer was saved.

## If it does not work

| What happened | Likely cause | What to do |
| --- | --- | --- |
| Stream answered normally, not "Sent to Claude Code." | Stream did not treat it as addressed to the folder | Have them start with the name: "Claude Code, …". Run `claude-stream setup` to verify the folder |
| Stream said "Sent to …" but `status` shows no request | The webhook did not reach this computer | In the app's Webhook screen, read the "Last delivery failed" line. "TLS connection failed" means the public address is down: run `claude-stream check` |
| The app shows "returned HTTP 401" | The secret on the computer does not match the phone | They run `claude-stream secret` again |
| `status` shows the request was "not for Claude Code" | Stream's answer was not its forwarding acknowledgment | Tell them exactly what Stream answered; this is worth reporting |
| The request arrived but nothing was typed | Claude Code was waiting at a prompt, or its prompt was not empty | They answer the prompt or clear the draft in the session, then speak again |
| No answer was saved | Claude Code is still working, or waiting for permission | They look at the session |
| The session says "Not logged in" | Claude Code's sign-in expired | They run `/login` in the session |

## Tell the person, at the end

- What you installed and where: `~/.local/bin/claude-stream`, and settings in `~/.claude-stream/`.
- That what they say to Claude Code is typed into that session with the same authority as their
  keyboard, and that the session's final answers are saved as notes in their Stream account.
- How to stop: turn the Webhook switch off in the app. How to remove it: delete the Claude Code
  folder in Stream, remove `~/.claude-stream` and `~/.local/bin/claude-stream`, and stop the Funnel.
- That the README has the full details: https://github.com/elide-interfacees/claude-code-stream
