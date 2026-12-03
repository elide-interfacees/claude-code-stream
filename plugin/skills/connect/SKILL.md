---
description: Connect the user's Stream ring to this Claude Code session. Use when they ask to connect, set up, check or fix Stream, their ring, or the Stream webhook.
---

# Connect Stream to Claude Code

Stream is a voice ring. Once connected, what the user says to their "Claude Code" folder arrives in
this session as a channel event, and what you pass to the `reply` tool is saved as a note in that
folder, where the ring reads it back. Walk them through it in plain words, one step at a time, doing
every step you can yourself. Keep each message short; they may be holding a phone.

All the tools below belong to this plugin's `stream` server.

## Steps

1. **Check where things stand.** Call `stream_status` and skip whatever is already done. Call it
   again after each step below.
   - If the listener is not listening because Claude Code was started without this channel, nothing
     else will work from this session. Give them the start command from the status, alone in a
     fenced code block, and tell them to exit, run it, choose "I am using this for local
     development" when Claude Code asks, and then run `/stream:connect` again.
   - If the port is taken, tell them what holds it, as the status says. Only one process can
     listen there. If it is the `claude-stream` script, they stop that first.

2. **Sign in to Stream.** If the status says not signed in, call `stream_login`. It opens the
   approval page in the browser on this computer and returns the address. Tell them to approve it
   there, then call `stream_status`.
   - Over SSH, or when no browser opens: call `stream_login` with `open_in_browser` false and give
     them the address alone in a fenced code block. They open it on their own computer and approve.
     The browser then lands on a `127.0.0.1` page that does not load. They copy that whole address
     from the address bar and paste it here, and you pass it to `stream_login_finish`. That address
     works once, and only for this sign-in.

3. **The folder.** Call `stream_setup_folder`. It creates their "Claude Code" folder, or confirms
   it, so Stream answers "Sent to Claude Code." when they talk to you. If a folder with that name
   has a different instruction, the tool does not change it: read them the instruction it returns
   and have them set it in the Stream app.

4. **A permanent https address the phone can reach.** The Stream phone app posts to it, and it
   must reach the local port in the status (8787 unless they set `CLAUDE_STREAM_PORT`). It has to
   stay the same across restarts. Any tunnel or server that gives them such an address is fine. Do not use one whose
   address changes (`cloudflared tunnel --url`, a trycloudflare.com address, an ngrok address they
   did not reserve), even to try things out, and never start one yourself.
   Ask whether they already have a permanent address forwarding to this computer. If not, ask
   before you run anything:
   - **Tailscale Funnel**, if Tailscale is on this computer: `tailscale funnel --bg <port>` gives
     `https://<computer>.<tailnet>.ts.net` and keeps it across reboots. On macOS the command may
     only exist as `/Applications/Tailscale.app/Contents/MacOS/Tailscale`. Funnel may need enabling
     once in their Tailscale admin console; the command prints the link. `tailscale funnel status`
     shows the address.
   - **A Cloudflare named tunnel**, if they have a domain on Cloudflare.
   - **ngrok with a domain they reserved**: `ngrok http --url=<their domain> <port>`.
   - **Their own server or reverse proxy** that forwards https to this computer's port.
   - **Tailscale Serve**, if Tailscale also runs on their phone and they want nothing public:
     `tailscale serve --bg <port>`. The webhook then fails whenever Tailscale is off on the phone.

5. **Check the address.** Call `stream_check_address` with it. It proves the address reaches this
   session's listener and returns the address as Stream needs it. If it fails, fix the forwarding
   before going on; do not send them to the phone with an address that has not passed.

6. **Point Stream at it.** Give them the address alone in a fenced code block. In the Stream app
   they open Settings → Other Tools → Developer (Webhook), paste it, and turn on **Send interactions** and
   **Sign requests**.

7. **The signing secret, never in this chat.** Stream shows a signing secret under Sign requests.
   It starts with `swh_`. It must not be pasted to you: this chat is stored and sent to a model.
   If they paste it anyway, tell them to tap Regenerate in Stream and use the new one. No tool of
   this plugin accepts it. They tap Copy in Stream and save it one of two ways:
   - In a second terminal on this computer, this command asks for it without showing it, and it
     counts from the next ring message on. Give it alone in a fenced code block:

     ```
     python3 "${CLAUDE_PLUGIN_ROOT}/server.py" secret
     ```

     `claude-stream secret` does the same, if they have that script.
   - Or `/plugin configure stream@claude-code-stream` in Claude Code, which asks for it in a masked
     field and keeps it in the system's credential store. It counts after they restart Claude Code
     with the same start command.

   Then call `stream_status` and check that the signing secret is saved.

8. **Try it.** They say "Claude Code, can you hear me?" to their ring. Stream itself answers "Sent
   to Claude Code." A moment later the words arrive here as a channel event, and you answer with
   `reply`. Claude Code may ask them to allow the `reply` tool the first time; they should allow it
   for the session. Then they ask the ring "What did Claude Code say?"
   If nothing arrives, call `stream_status` and read "Last request", "Last passed on" and "Last
   reply saved" instead of guessing: no request means the address, the webhook switches or the secret (the Stream app's Webhook
   screen says which: "returned HTTP 401" is the secret), and a request that was passed on without reaching you means
   Claude Code did not accept this server as a channel (its startup notice says why).

## Good to know

- You hear only what Stream answered "Sent to Claude Code." to. Everything else they say to Stream
  stays with Stream.
- Answer every channel event with `reply`, once, in one to three short plain sentences. If you do
  not, a note saying Claude Code did not finish is saved for them after 15 minutes.
- Stream asks them to approve the sign-in again after a long time. When replies stop being saved,
  call `stream_status` and then `stream_login`.
