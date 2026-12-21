# claude-code-stream

Talk to a running Claude Code session through your [Stream](https://stream.sandbar.com) ring.

- Say **"Claude Code, …"** to your ring.
- Stream answers **"Sent to Claude Code."**
- Your words are typed into the Claude Code session on your computer, like your own keyboard.
- Its answer is saved to a **Claude Code** folder in Stream. Ask **"What did Claude Code say?"** to hear it.

Everything else you say to Stream stays with Stream.

`claude-stream` is one Python file with no dependencies, which you run next to Claude Code.

**This repo is a reference, meant to be changed.** It shows one careful way to connect an agent to
Stream's webhook, and it is written so an engineer can read it in one sitting and adapt it: point it
at a different agent, change what gets passed on, or change where answers go. It is example code,
not a supported product. Start with [Make it your own](#make-it-your-own), and read
[What it does on your computer](#what-it-does-on-your-computer) and [Limits](#limits) before you use it.

**Two ways to run it.** Both ship in this repo and share the same setup:

| | `claude-stream` script | `stream` plugin |
| --- | --- | --- |
| How your words reach Claude Code | Typed into the session's terminal (tmux) | Claude Code's [channels](https://code.claude.com/docs/en/channels) |
| Works for anyone today | Yes | Only where channels are allowed |
| Use it when | You want it to work now | Your Claude plan or admin allows this channel |

The plugin is the better design: nothing is typed into a terminal and Claude Code handles delivery.
It is not the default because channels are a research preview, and during the preview Claude Code
only accepts channels on Anthropic's approved list or on your organization's own list. Until this
plugin is on one of those, every launch needs a development flag and a warning prompt. See
[Claude Code plugin](#claude-code-plugin-channels-preview).

## Before you begin

- A Stream ring and the Stream app on iPhone, updated to the latest version.
- The **Claude Code CLI**, signed in (`claude --version`). Tested with 2.1.334. The desktop app is not enough.
- **Python 3.10** or newer, and **tmux 3.0** or newer (`brew install tmux`). Tested on macOS with tmux 3.6a.
- An **https address your phone can reach, that stays the same** and forwards to this computer. Any
  tunnel or server that gives you one works, public or on a private network your phone is on; see [step 2](#2-give-your-computer-a-permanent-address).

## Set up

**Fastest: let your agent do it.** In Claude Code (or another coding agent) on the computer you want
to use, say:

> Read https://raw.githubusercontent.com/elide-interfacees/claude-code-stream/main/AGENT_SETUP.md and set up my Stream ring with Claude Code.

[AGENT_SETUP.md](AGENT_SETUP.md) is written for the agent. It installs the script, finds or sets up
your address, checks each step, and hands you the three things only you can do: approve the
Stream sign-in, flip the switches in the Stream app, and type the signing secret into your own
terminal. The agent never sees the secret.

Or do it by hand:

### 1. Install

```bash
mkdir -p ~/.local/bin
curl -fsSL https://raw.githubusercontent.com/elide-interfacees/claude-code-stream/main/claude-stream -o ~/.local/bin/claude-stream
chmod +x ~/.local/bin/claude-stream
```

If `claude-stream` is not found afterwards, add `~/.local/bin` to your `PATH`.

### 2. Give your computer a permanent address

The Stream app on your phone sends the webhook, so your phone has to reach this computer over https,
at an address that forwards to `127.0.0.1:8787` and does not change. It can be a public address, or a
private one on a network your phone is also on. Nothing here depends on which tool
provides it. Use what you already have:

| Option | Command | Address you get |
| --- | --- | --- |
| [Tailscale Funnel](https://tailscale.com/kb/1223/funnel) | `tailscale funnel --bg 8787` | `https://<computer>.<tailnet>.ts.net` |
| [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/) (named, on your domain) | `cloudflared tunnel run <name>` with an ingress rule to `http://127.0.0.1:8787` | `https://<name>.<your-domain>` |
| [ngrok](https://ngrok.com/docs/) with a reserved domain | `ngrok http --url=<your-domain> 8787` | your reserved domain |
| Your own server or reverse proxy | Forward https to `127.0.0.1:8787` on this computer | your own |
| Private, nothing public: [Tailscale Serve](https://tailscale.com/kb/1312/serve), with Tailscale also running on your phone | `tailscale serve --bg 8787` | `https://<computer>.<tailnet>.ts.net`, reachable only from your own devices |

Two things to avoid:

- **Addresses that change.** A Cloudflare quick tunnel (`trycloudflare.com`) or an ngrok address you
  did not reserve gets a new name on restart. The webhook then fails without telling you.
- **A private address your phone is not connected to.** With Tailscale Serve, the webhook fails
  whenever Tailscale is off on the phone.
- **Anything that changes the request body.** The signature covers the exact bytes Stream sent.

Whatever you choose, [step 5](#5-check-the-address) proves it reaches this listener. If your port is
not 8787, set `CLAUDE_STREAM_PORT`.

### 3. Turn on the webhook in Stream

In the Stream app, open **Settings → Other Tools → Developer (Webhook)**. Paste the address, then turn on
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

## Make it your own

The pattern is the same for any agent, not only Claude Code. If you are building your own receiver,
these are the parts worth copying, and where each one lives in `claude-stream`:

| Practice | Why | Where |
| --- | --- | --- |
| Verify the signature on the raw body, and reject old timestamps | Anyone can find a public address | `signed_by_stream` |
| Answer the phone with a 2xx at once, then do the work | Stream waits 5 seconds and sends once | `Handler.do_POST` |
| Ignore repeats by `interaction_id` | A delivery can arrive more than once | `duplicate` |
| Act only on what Stream forwarded to your folder | Everything you say reaches the webhook, not only what is for your agent | `forwarded` |
| Treat `reply` as what Stream already said, never as an instruction | It is context for your agent, and it may be absent | `heard` |
| Give the agent its own folder, and save answers there as notes | Stream then stops saving those messages and can read answers back | `ensure_folder`, `note` |
| Keep answers short and plain | They are read aloud | `HEARS` |
| Say so when something fails | Otherwise the user hears "Sent to …" and then nothing | `tell` |
| Keep the signing secret out of logs, chats and the agent's context | It is a password | `ask_secret`, `store` |

Common changes:

- **A different agent.** Keep the listener and the Stream calls. Replace `hand_over` (how a message
  reaches the agent) and `watch` (how its answer is collected) with your agent's own API.
- **A different name.** Set `STREAM_FOLDER`. It is the folder's title and the name you say.
- **Different rules for what gets through.** Change `forwarded`. Keep it strict: a wrong match here
  means your agent acts on something that was not meant for it.
- **Somewhere else for answers.** Change `note`. Anything that ends up as a note in the folder is
  what Stream reads back.

The webhook's fields are listed under [What Stream sends](#what-stream-sends). Tests live in `tests/`
and run without a ring, a phone or a Stream account; run them after any change.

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
`claude-stream check` requests your own address once.

## Disconnect

1. In the Stream app, turn the webhook off under **Settings → Other Tools → Developer (Webhook)**.
2. Stop the listener: `tmux kill-session -t =ring-<folder>`, or Ctrl-C where `claude-stream start` runs.
3. Delete the **Claude Code** folder in the Stream app, or clear its instruction. Otherwise Stream
   keeps answering "Sent to Claude Code." to words that now go nowhere.
4. Remove what the tool stored: `rm -rf ~/.claude-stream`.
5. Stop the tunnel or forwarding rule you set up in step 2. With Tailscale: `tailscale funnel reset`, which turns off every Funnel on this computer.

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
| The app or `check` says the TLS or secure connection failed | Nothing is reaching this computer: the tunnel is down. On Tailscale, Funnel is off or the tailnet policy does not allow it | Check that your tunnel is running. On Tailscale: `tailscale funnel status`, and allow Funnel for this computer in the tailnet's access controls |
| `check` says something answered, but not this listener | The address forwards to another port or program | Point the tunnel at `127.0.0.1:8787` |
| Webhook settings show "Could not connect to the host" | The listener or the tunnel is not running | Start both, then speak again |
| Webhook settings show "returned HTTP 401"; `ring-log` prints `rejected a request` | The secret on the computer does not match the phone | Run `claude-stream secret` |
| You think the secret leaked | | Press **Regenerate** in the app's webhook settings, then run `claude-stream secret` |
| `ring-log` prints nothing | The webhook is off, or the Stream app is out of date | Check **Settings → Other Tools → Developer (Webhook)** |
| `the app did not include Stream's answer` | An older app build | Update the Stream app |
| `not delivered: no Claude Code session is connected` | The session was closed | Run `claude-stream` again, or `claude-stream connect <name>` |
| `sent to … through the inbox, because …` | A typing check did not hold; the reason is printed | Empty the prompt, leave copy mode, or answer the prompt at the keyboard |
| `no answer from … in time` | Claude Code is waiting at a prompt, or the work took longer than `STREAM_ANSWER_WAIT` | Answer at the keyboard |
| `the Stream sign-in has expired` or `Stream no longer accepts this sign-in` | Stream asks you to approve again after a long time | Run `claude-stream login` |
| Signing in over SSH: the browser ends on a `127.0.0.1` page that does not load | The sign-in finishes on the computer that runs `claude-stream`, not the one with the browser | Copy that page's whole address and paste it into the waiting `claude-stream login` prompt |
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

## Claude Code plugin (channels, preview)

`plugin/` is a second way to do the same job: a Claude Code plugin named `stream`. It does not
replace `claude-stream`.

The plugin uses Claude Code's [channels](https://code.claude.com/docs/en/channels). Claude Code
starts `plugin/server.py` as an MCP server. The server listens for the Stream webhook, pushes what
you said into the session as a channel event, and gives the session a `reply` tool. What the session
passes to `reply` is saved as a note in your **Claude Code** folder. Nothing is typed into a
terminal, and no transcript is read.

It is one Python file with no dependencies: no tmux, no Node, no Bun. Like the script, it is example
code for developers, not a supported product.

**Why it is not the default.** Channels are a research preview. Claude Code accepts a channel only
if Anthropic has approved it or your organization's admin has. This plugin is on neither list yet,
so on a personal plan it needs the development flag below on every launch, and on a Team or
Enterprise plan an admin has to allow it first. If your admin allows it, prefer the plugin.

It has been tested live with Claude Code 2.1.335 and a real ring, both directions, from a clean
install. `tests/test_plugin_server.py` also drives the server with a stand-in MCP client, a stand-in
Stream and a stand-in for the browser.

### Channels are a research preview

From the Claude Code docs: channels "require Anthropic authentication through claude.ai or a Console
API key, and are not available on Amazon Bedrock, Google Cloud's Agent Platform, or Microsoft
Foundry." The flag syntax and the protocol can change.

Two things must allow this plugin before any message arrives:

1. **Your organization.** On a claude.ai Team or Enterprise plan, channels are blocked until an Owner
   turns them on under [Organization settings → Claude Code → Channels](https://claude.ai/admin-settings/claude-code),
   or sets `channelsEnabled` to `true` in managed settings. Pro and Max accounts without an
   organization skip this.
2. **Each launch.** This plugin is not on Anthropic's approved channel list, so `--channels` alone
   does not register it. Start Claude Code with the development flag:

   ```bash
   claude --dangerously-load-development-channels plugin:stream@claude-code-stream
   ```

   Claude Code shows a development channels warning. Choose **I am using this for local
   development**. The flag is not listed in `claude --help`; it works anyway. It skips the approved
   list only: the organization setting still applies.

   A Team or Enterprise admin can instead approve the plugin for everyone, in managed settings. Then
   `claude --channels plugin:stream@claude-code-stream` is enough. This list replaces Anthropic's
   default list, so name the other channels you use too.

   ```json
   {
     "channelsEnabled": true,
     "allowedChannelPlugins": [
       { "marketplace": "claude-code-stream", "plugin": "stream" }
     ]
   }
   ```

### What you need

- A Stream ring and the Stream app on iPhone, updated to the latest version.
- The **Claude Code CLI**, signed in with claude.ai or a Console API key. Written against the
  channels docs and Claude Code 2.1.335.
- **Python 3.10** or newer as `python3`. macOS or Linux.
- A permanent **https address** for your computer, as in [Before you begin](#before-you-begin) above.

### Install

In a Claude Code session:

```
/plugin marketplace add elide-interfacees/claude-code-stream
/plugin install stream@claude-code-stream
```

On Claude Code 2.1.275 or later, one line does both:

```
/plugin install stream --marketplace elide-interfacees/claude-code-stream
```

Choose the user scope. The install may ask for a **Webhook signing
secret**; you can leave it empty and save the secret later (see [The signing secret](#the-signing-secret)).

Then exit, and start Claude Code in the project you want to talk to:

```bash
cd ~/code/my-project
claude --dangerously-load-development-channels plugin:stream@claude-code-stream
```

### Connect

In that session, run:

```
/stream:connect
```

The skill checks where things stand and walks you through the rest: sign in to Stream, create the
**Claude Code** folder, give your computer a permanent address, prove
that the address reaches this session, paste it in the Stream app with **Send interactions** and
**Sign requests** on, and save the signing secret.

If you already set up `claude-stream` on this computer, most of it is done: both keep their state in
`~/.claude-stream`. Stop the script's listener first (`tmux kill-session -t =ring-<folder>`). Only
one process can listen on the port.

### The signing secret

No tool of the plugin accepts the secret, so it never passes through the model. Save it one of
three ways:

- `python3 <plugin folder>/server.py secret` in a terminal. `/stream:connect` prints the full
  command. It asks without showing what you paste, and counts from the next ring message on.
- `claude-stream secret`, if you have the script. Same place, same effect.
- `/plugin configure stream@claude-code-stream`, a masked field in Claude Code. The value is kept in
  your system's credential store and handed to the server when it starts, so restart Claude Code
  after you set it. When this one is set, it is the one used.

### Try the plugin

Say: **"Claude Code, how many files are in this project?"**

- Stream answers "Sent to Claude Code."
- The session shows the event and starts working. Claude sees
  `<channel source="plugin:stream:stream" interaction_id="…" stream_said="Sent to Claude Code.">`
  with your words inside, on one line, control characters removed.
- When it is done, it calls `reply`. Claude Code may ask you to allow that tool the first time.
- Say: **"What did Claude Code say?"**

`stream_status` (ask the session, or run `/stream:connect`) shows the listener and port, whether a
secret is saved, the sign-in, the folder, and the times of the last request, delivery and saved reply.
The server also logs to `~/.claude-stream/plugin.log`. The log counts characters; it does not keep
your words.

### How it differs from the script

| | `claude-stream` | The plugin |
| --- | --- | --- |
| How your words arrive | Typed at the prompt of a tmux pane | A channel event |
| How the answer is found | Read from the session's transcript | The session calls `reply` |
| What it depends on | The look of the prompt, the transcript format, the inbox socket | The channels contract, a research preview |
| Which session hears the ring | The one you connect; `claude-stream connect` moves it | The one started with the channel flag |
| What it needs | tmux | Channels allowed for your account, and the flag on each launch |

**One session owns the port.** An enabled plugin's server starts in every Claude Code session. This
one listens only when the command line of the Claude Code that started it names it after `--channels`
or `--dangerously-load-development-channels`. Other sessions get the tools and leave the port alone.
If two sessions were started with the flag, the first has the port, and `stream_status` in the second
says who holds it.

### Limits of the plugin

- **A preview.** The channel contract can change in any Claude Code release.
- **Claude Code does not tell the server whether it accepted the channel.** If your organization
  blocks channels, events are dropped without an error. You then get the note "it did not finish
  within 15 minutes" in the folder. Read Claude Code's startup notice: it says why a channel did not
  register.
- **The session must be open.** A message sent while Claude Code is closed, or your computer is
  asleep, is lost, as with the script.
- **Permission prompts stop it.** If the session waits at a permission prompt, the reply waits too.
  The tool is `mcp__plugin_stream_stream__reply`; allow it once.
- **A busy session takes the event on its next turn.** Several events that arrive meanwhile are
  delivered together.
- **One note per ring message.** A second `reply` for the same message is refused. A reply of
  `[SILENT]` saves nothing. After `STREAM_ANSWER_WAIT` seconds without a reply, one note says it did
  not finish; a reply that comes later is still saved.
- **Waiting messages do not survive a restart.** When Claude Code exits or reconnects the server, each
  message still waiting gets the note "the session closed before it answered."
- **It reads Claude Code's command line** (`ps`) to decide whether to listen. If Claude Code was
  started in a way that hides the flag, the server does not listen, and `stream_status` says so.
- **It keys on Stream's English acknowledgment**, exactly as the script does.
- **Port 8787** is also the default of Anthropic's `fakechat` demo channel. Set `CLAUDE_STREAM_PORT`
  if you run both.

It reads the same variables as the script, from the shell that starts Claude Code:
`CLAUDE_STREAM_PORT`, `STREAM_FOLDER`, `STREAM_ANSWER_WAIT`, `STREAM_MCP_URL` and `CLAUDE_STREAM_HOME`.
It does not read `PORT` or `STREAM_RING_TAG`.

### When to use which

- **The plugin**, when channels are allowed for your account and you want the documented path: no
  typing into a terminal, no tmux, and the session answers through a tool.
- **The script**, when your organization has not enabled channels, when you use Claude Code through
  Bedrock, Vertex or Foundry, or when you want to move the ring between sessions that are already
  running.

### Next

- **Permission relay.** A channel can declare `claude/channel/permission` and receive Claude Code's
  permission prompts, so you could approve or deny a tool call from the ring. This version does not
  declare it: prompts are answered at the keyboard.
