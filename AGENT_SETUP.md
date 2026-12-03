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
   it in the Stream app (Settings → Other Tools → Developer (Webhook) → Regenerate) and do not use the pasted value.
2. **Do not read or list anything in `~/.claude-stream/`.** It holds their Stream sign-in and the
   secret. Use `claude-stream status` to see state.
3. **Do not run bare `claude-stream` or `claude-stream start` yourself.** They open an interactive
   session and take over the terminal. Those are the person's to run.
4. **Ask before changing anything outside this setup:** installing packages, starting a tunnel,
   or editing shell profiles. Say what you will run and why, then wait for a yes.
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
for t in tailscale cloudflared ngrok; do command -v $t; done; ls /Applications/Tailscale.app/Contents/MacOS/Tailscale 2>/dev/null
```

Needed: the Claude Code CLI (signed in), Python 3.10 or newer, tmux 3.0 or newer, and a way to give
this computer an https address their phone can reach and that does not change. No particular tunnel
is required.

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

## Step 3 (You, with a yes): a permanent address the phone can reach

The Stream app on their phone must reach this computer over https, at an address that does not
change and that forwards to the listener's local port (8787 unless `CLAUDE_STREAM_PORT` says
otherwise). **Any tunnel or server that provides that is fine.** Do not steer the person to one
product.

1. **Ask first:** "Do you already have an https address that forwards to this computer, public or on a
   private network your phone is on?" If
   yes, use it, and ask which local port it forwards to.
2. **Look for one that is already running**, read-only:

   ```bash
   tailscale funnel status          # macOS app: /Applications/Tailscale.app/Contents/MacOS/Tailscale
   cloudflared tunnel list
   pgrep -fl "ngrok|cloudflared"
   ```

   If something already forwards to a local port, prefer reusing it: use that address, and set
   `CLAUDE_STREAM_PORT` to that port in every later command.
3. **If there is none, offer what is installed**, and ask before running anything:

   | They have | What to run | Notes |
   | --- | --- | --- |
   | Tailscale, signed in | `tailscale funnel --bg 8787` | Prints `https://<computer>.<tailnet>.ts.net`. If it says **"Funnel is not enabled on your tailnet"**, stop: an admin of their tailnet has to allow it. Give them the link it printed. Do not change the policy |
   | cloudflared and a domain on Cloudflare | A named tunnel with an ingress rule to `http://127.0.0.1:8787` | They create or choose the tunnel and hostname; you can write the config |
   | ngrok with a reserved domain | `ngrok http --url=<their domain> 8787` | Only with a domain they reserved |
   | Their own server or reverse proxy | Forward https to this computer's port | They configure it |
   | Tailscale on this computer **and on their phone**, and they want nothing public | `tailscale serve --bg 8787` | Same `ts.net` address, reachable only from their own devices. The webhook fails whenever Tailscale is off on the phone; tell them that |

   If nothing is installed, say so, list these options in one line each, and let them choose.
4. **Refuse addresses that change.** A Cloudflare quick tunnel (`trycloudflare.com`) or an ngrok
   address they did not reserve gets a new name on restart, and the ring then fails silently.
5. Whatever they use must pass the request body through unchanged: the signature covers the exact
   bytes.

Write the address down for Step 5 and Step 6. Step 6 proves it works, whichever tool provides it.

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

1. Open the Stream app → **Settings → Other Tools → Developer (Webhook)**.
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
| the secure connection failed | Nothing is reaching this computer: the tunnel is down, or on Tailscale, Funnel is off or not allowed | Check that their tunnel is running. On Tailscale: `tailscale funnel status`, and the tailnet's access controls |
| something else answered | The address reaches a different program | The tunnel forwards to another port; match it with `CLAUDE_STREAM_PORT` |
| quick tunnel refused | The address will change on restart | Use an address that stays the same: a named tunnel, a reserved domain, Tailscale Funnel or their own server |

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
| Stream said "Sent to …" but `status` shows no request | The webhook did not reach this computer, or it arrived with a wrong signature | In the app's Webhook screen, read the "Last delivery failed" line. "TLS connection failed" means the public address is down: run `claude-stream check`. "returned HTTP 401" is the next row |
| The app shows "returned HTTP 401" | The secret on the computer does not match the phone | They run `claude-stream secret` again |
| The `ring-log` tmux window says "not for Claude Code" | Stream's answer was not its forwarding acknowledgment | Tell them exactly what Stream answered. If Stream did say "Sent to …", open an issue on the repository with that wording |
| The request arrived but nothing was typed | Claude Code was waiting at a prompt, or its prompt was not empty | They answer the prompt or clear the draft in the session. Check `status` before they repeat it: a message held in the session's inbox is delivered once the session is free |
| No answer was saved | Claude Code is still working, or waiting for permission | They look at the session |
| The session says "Not logged in" | Claude Code's sign-in expired | They run `/login` in the session |

## Tell the person, at the end

- What you installed and where: `~/.local/bin/claude-stream`, and settings in `~/.claude-stream/`.
- That what they say to Claude Code is typed into that session with the same authority as their
  keyboard, and that the session's final answers are saved as notes in their Stream account.
- How to stop: turn the Webhook switch off in the app. How to remove it: delete the Claude Code
  folder in Stream, remove `~/.claude-stream` and `~/.local/bin/claude-stream`, and stop the tunnel.
- That the README has the full details: https://github.com/elide-interfacees/claude-code-stream
