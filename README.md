<p align="center">
  <img alt="pi.lot icon" src="pi.lot_icon.png" width="128">
</p>

<h1 align="center">pi.lot</h1>

<p align="center">
  Your personal AI assistant on Telegram and Android.
</p>

---

**pi.lot** connects the [pi Coding Agent](https://github.com/earendil-works/pi/tree/main/packages/coding-agent) to Telegram, the [native Android app](android/README.md), or both. You can chat with pi to write code, research topics and manage files.

One backend serves both clients. With no bot token it starts in Android mode. You can also use Telegram alone or share pi sessions and queues between clients. In the [Android chat](android/README.md#chat-and-commands), type `/` for command suggestions or use **⋮ → Search chat** to search recent messages, file captions and answers to agent questions.

## Contents

- [What does pi.lot do?](#what-does-pilot-do)
- [How it works](#how-it-works)
- [Quick Start](#quick-start)
- [Important Settings](#important-settings)
- [Bundled Skills](#bundled-skills)
- [Adding Custom Skills](#adding-custom-skills)
- [Chat commands](#chat-commands)
- [Sessions](#sessions)
- [Cronjobs — Reminders & Automation](#cronjobs)
- [Acknowledgements](#acknowledgements)

---

## What does pi.lot do?

- **Chat with pi** — Ask questions, have code written, analyze files, or research topics.
- **Send & receive files** — Send files (e.g. logs, images, documents) for pi to analyze. Ask "send me the log file back" to receive local files.
- **Sessions** — pi remembers the context of your conversation. You can switch between different projects or start fresh anytime.
- **Automation** — Create reminders or recurring tasks, e.g. "Every morning at 8 AM, summarize my emails".
- **Skills extend pi** — Add extra capabilities like YouTube summaries, web search, Gmail access, or smart-home control.

---

## How it works

The runtime has one intentionally simple path:

1. A Telegram update or a paired Android client sends a message to pi.lot.
2. The bridge routes messages and commands to the selected session.
3. Each live session has its own sequential queue and pi process via `pilot/pi_rpc.py`.
4. Streaming pi events update a temporary message.
5. The completed answer replaces the progress message in the active chat.

The small modules around that flow each have one job:

| Module | Responsibility |
|--------|----------------|
| `pilot/__main__.py` | Starts the application for `python -m pilot` |
| `pilot/app.py` | Starts the selected clients and routes Telegram updates |
| `companion/` | Handles Android pairing, chat, files and live views |
| `pilot/commands.py` | Defines slash commands, aliases, help, buttons and menu entries |
| `pilot/queue.py` | Runs prompts and session changes in order, handles stop and retries |
| `pilot/sessions.py` | Lists, switches and remembers sessions; handles idle timeouts |
| `pilot/events.py` | Translates pi events into reply updates |
| `pilot/replies.py` | Owns the current reply, typing indicator, Telegram edits and final delivery |
| `pilot/extension_ui.py` | Handles interactive questions and callbacks |
| `pilot/inbox.py`, `pilot/outbox.py` | Read scheduled prompts and deliver queued messages and files |
| `pilot/persistence.py` | Reads and writes authorization, behavior and settings |
| `pilot/workers.py` | Tracks live sessions and stops idle background processes |
| `pilot/config.py` | Loads and persists configuration |
| `pilot/pi_rpc.py` | Starts pi and exchanges JSON RPC messages |
| `pilot/assistant_messages.py` | Extracts text, thinking, and errors from pi messages |
| `pilot/session_info.py` | Reads titles and timestamps for `/sessions` |
| `pilot/telegram_format.py` | Converts and splits output for Telegram |

Add a Telegram command to `COMMANDS` in `pilot/commands.py`. Unknown commands go to pi.
`/steer` goes directly to a running pi stream, bypassing the normal prompt queue.

Add a pi tool as one top-level `.ts` file in `pilot/pi_extensions/`. Docker copies
that directory into pi's global extensions folder. Keep shared helpers in `lib/`
without an extension entry point. The Telegram tools use `lib/outbox.ts` to publish
complete JSON records for `pilot/outbox.py`.

Run `python -m pytest -q` (pytest and pytest-asyncio) and `node --test tests/*.mjs`
(pi on PATH). The tests do not require a bot token or provider credentials.

Bundled skills remain self-contained below `pilot/skills/`. They communicate
with the bridge through pi or the small file inboxes under `/workspace/data`.

---

## Quick Start

Install Git and start Docker on the computer that will run pi.lot. For Android,
[download the Android APK](android/README.md#install-the-app) and sign the phone and
server into the same Tailscale network, or use your own HTTPS proxy.

```bash
git clone https://github.com/oliverruoff/pi.lot.git
cd pi.lot
./deploy.sh setup
```

Already in the checkout? Run **`./deploy.sh setup`**. The wizard saves your
choice in `.env`, builds the required image and starts one backend.

| Choose | Next step |
|---|---|
| **1 · Android** (Enter) | No bot, token or Telegram account required. If offered, approve Tailscale Serve. Scan the terminal QR code in pi.lot, check the destination and tap **Connect**. |
| **2 · Telegram** | Create a bot with [@BotFather](https://t.me/botfather). Send **`/start`** privately to your bot, then paste the token at the hidden prompt. The first user becomes the owner. |
| **3 · Both** | Set up the bot as above, then run **`./deploy.sh pair`** on the server. Choose where to receive replies with `/toggle app` or `/toggle telegram`. |

**[Choose an AI provider](#connect-and-select-a-model)** by sending `/connect` in the chat. You can sign in
with OpenAI or use an OpenRouter key, then choose a model. Skip this step if
pi already has a configured provider.

- **New phone or expired code** — Run `./deploy.sh pair` for a new three-minute
  code. You can also paste the whole address and code into **Server URL**.
  See [HTTPS and pairing](android/README.md#connect-over-tailscale) for alternatives.
- **Change clients** — Run `./deploy.sh setup` again. The wizard preserves the
  workspace, custom settings and any existing bot token in `.env`. Android
  mode leaves the token out of the running service.
- **Update** — Run `./deploy.sh` to update the checked-out branch and redeploy
  with the saved settings. Setup and updates back up the workspace to
  `backups/pi-lot-workspace.tar.gz` and keep the previous container until
  startup succeeds. If startup fails, the script restores the previous
  container and settings. Updates do not generate pairing codes.
- **Revoke all phones** — Run `./deploy.sh unpair` on the server.

### Manual Docker

For Android or both clients use the [companion image](android/README.md#manual-docker).
For Telegram alone, set `TELEGRAM_BOT_TOKEN` in `.env` and run

```bash
docker build -t pi-lot .
docker run -d --name pi-lot --env-file .env --restart unless-stopped \
  -v "$PWD/workspace:/workspace" pi-lot
```

### Important: Persist Your Data

Make sure to mount the `/workspace` directory as a volume (see examples above). It contains:

- Your pi sessions (conversation history)
- Your `BEHAVIOR.md` prompt
- Your personal skills
- Saved memories
- Cronjobs and received files

Without this volume, the next container replacement loses the workspace.

The behavior prompt lives exclusively in `/workspace/BEHAVIOR.md` (typically
`./workspace/BEHAVIOR.md` on the host). It is initialized from the bundled
default, then read again for every new session. You can edit it directly or use
`/behavior_change`.

---

## Important Settings

All settings are configured via environment variables — either in the `.env` file or passed directly at Docker startup.

### Chat mode

| Variable | Description |
|----------|-------------|
| `PILOT_MODE` | `android`, `telegram` or `both`. Explicit selection takes precedence over legacy switches. |
| `TELEGRAM_BOT_TOKEN` | Required for `telegram` and `both`. The legacy name `BOT_TOKEN` still works. |

Without `PILOT_MODE`, a bot token selects Telegram. Add `PILOT_COMPANION=1`
to include Android. Without a token or with `PILOT_ANDROID_ONLY=1` the
backend uses Android alone. For unattended installs, put these settings in
`.env` before running `./deploy.sh`.

**Upgrading an older workspace** — Supply the token in `.env` if you want to
use Telegram. The backend no longer loads or saves tokens in
`data/config.json`. Saved owner IDs remain available when Telegram is enabled again.

### Connect and select a model

Provider credentials, model and thinking are optional at startup. Run `/connect`
(or `/connect openrouter` / `/connect openai-codex`) in the Android app or the private
Telegram chat. The routine connects the provider, shows available models as
paged buttons and then shows the model's supported thinking levels. OpenRouter uses an API key.
`openai-codex` uses pi's native OpenAI subscription OAuth login. For a remote container,
choose the device-code login. Open the link and enter the code on the OpenAI page.
Alternatively, paste the full callback URL when using browser login.
Use `/cancel` to cancel. Device login expires after at most five minutes.

- `/model openrouter/anthropic/claude-sonnet-4.6` selects a connected model.
- `/model` opens the provider/model button picker.
- `/thinking low` sets a supported thinking level. Unsupported values produce an
  error and leave the previous level unchanged.
- `/thinking` shows the current level and offers supported levels as buttons.

These commands use pi's model registry, capability checks, credential storage and
settings. Docker stores pi credentials and settings in `PILOT_DATA_DIR`
(`pi-auth.json` and `pi-settings.json`) so they survive redeploys. API keys entered
in Telegram pass through Telegram chat history. OAuth does not require sending
your OpenAI password to the bot.

For environment-based setup, optionally use the existing
`PI_ARGS=--provider openrouter --model anthropic/claude-sonnet-4.6 --thinking low`.
These flags supply the initial defaults. Once a model or thinking level is
selected in chat, pi.lot saves both in pi's settings and restores that
selection across new sessions, session switches and process restarts. Saved
selections take precedence over startup flags until another selection is made.

For other providers, see the [pi documentation](https://github.com/earendil-works/pi/tree/main/packages/coding-agent) for supported environment variables.

### Optional Settings

| Variable | Default | Description |
|----------|---------|-------------|
| `LOG_LEVEL` | `INFO` | Log detail level (`DEBUG`, `INFO`, `WARNING`) |
| `PILOT_SESSION_TIMEOUT_MINUTES` | `360` | Minutes of chat inactivity before pi.lot automatically starts a new session (exactly like `/new`). `-1` disables the automatic reset and sessions stay active forever. Invalid values (e.g. `0`) fall back to the default. |
| `GITHUB_PAT` | — | GitHub Personal Access Token, if pi should create pull requests or access repos |

---

## Bundled Skills

Skills are extensions that give pi additional capabilities. The following skills are included in the image by default:

| Skill | What it does | Required Settings |
|-------|-------------|-------------------|
| **memory** | Saves memories and information for you in `/workspace/memory` | None |
| **youtube-summarizer** | Summarizes YouTube videos from captions or local Whisper transcription and can create offline HTML comics | None. Whisper downloads its model on first use. |
| **brave-search** | Searches the web and news | `BRAVE_SEARCH_API_KEY` |
| **google-workspace** | Gmail, Calendar, Drive files and Contacts | [Connect Google](android/README.md#google) in the paired Android app |
| **gmail-access** | Legacy Gmail reading over IMAP | `GMAIL_EMAIL`, `GMAIL_APP_PASSWORD` |
| **home-assistant** | Controls your smart home (devices, automations) | `HOME_ASSISTANT_TOKEN` (optional `HOME_ASSISTANT_URL`) |
| **cronjobs** | Creates scheduled tasks and reminders | None |
| **browser-control** | Controls a browser (open pages, screenshots, clicks) | None |
| **backup-n-restore** | Sends portable backups to the active chat and safely restores them | None |

> **How to activate a skill:** Just ask pi — e.g. "Search the web for..." or "Read my unread emails". pi automatically detects which skill fits and uses it. If a skill needs an API key and it is missing, pi will tell you.

---

## Adding Custom Skills

There are two ways to extend pi with your own capabilities:

### 1. Let pi create the skill for you (recommended)

Simply tell pi what capability you need — e.g.:

> "Create a skill that fetches Apple's stock price for me every day."

pi handles the rest: it writes the skill files, places them in the correct directory, and activates them. The skill is saved under **`/workspace/skills`** and persists across container restarts (as long as you have mounted `/workspace` as a volume).

### 2. Create a skill manually

If you prefer to do it yourself:

1. Create a folder under **`/workspace/skills/my-skill/`**
2. Add a **`SKILL.md`** inside it. Describe what the skill does and how it works.
3. Optional: Add scripts, configuration files, or templates.
4. Restart the container or tell pi: *`/reload`* — pi will discover the new skill automatically.

**Important:** Always use `/workspace/skills`, not `/root/.pi/agent/skills`. Only `/workspace` survives a container restart.

---

## Chat commands

Use these commands in the app or the private bot chat. Contact commands require Telegram.

| Command | Function |
|---------|----------|
| `/connect`, `/model`, `/thinking` | Configure your AI provider, model and reasoning level |
| `/new` | Starts a new conversation (new session) |
| `/sessions` | Shows saved sessions |
| `/btw <text>` | Runs a prompt in a new background session without switching |
| `/async` | Leaves the current queue running and switches to a fresh session |
| `/steer <text>` | Redirects a running agent at its next steering opportunity; ignored when idle |
| `/context`, `/c` | Shows context tokens used / model context window |
| `/session <number>`, `/s <number>` | Switches to a specific session |
| `/behavior` | Shows the current behavior prompt |
| `/behavior_change <text>` | Changes how pi behaves in future sessions |
| `/stop` | Aborts the current response and clears the queue |
| `/help` | Shows this help |
| `/adduser <name>` | Creates a single-use recipient invitation, valid for 24 hours |
| `/users` | Lists contacts and pending invitations |
| `/removeuser <name>` | Removes a contact or revokes an invitation |

When both clients are enabled, the owner can send `/toggle` in either chat
to [switch delivery](android/README.md#notifications). `/toggle app`
keeps new prompts, progress, replies and files out of Telegram. `/toggle telegram`
restores Telegram delivery and silences Android chat alerts. `/toggle status`
shows the current choice. The setting persists across restarts. Telegram is
the default and `/unpair` restores it.

To send messages to someone else, use `/adduser Anna` and share the returned
link with Anna. Once she opens it and presses **Start**, you can ask pi:
“Send Anna a message that I will be ten minutes late.” pi uses
`list_telegram_contacts` and `send_telegram_message` to queue the message.
You can also ask “Send Anna report.pdf with the caption Monthly report.”
File captions are optional and limited to 1024 characters.
Only registered recipients can receive messages; delivery errors are reported
to the main user. Contacts and invitations persist in `data/contacts.json`.

Recipients cannot instruct pi or access your session. They can use `/stop` to
unsubscribe; for the main user, `/stop` still aborts the current run.
Invitations work only in private chats. Expired invitations can be removed and
recreated with `/removeuser` and `/adduser`.

Unknown slash commands and skills are forwarded directly to pi.

---

## Sessions

A session is a single conversation with pi. You can run multiple sessions in parallel — for example one for a Python project, one for research, and one for personal organization.

Your messages from the bot start with `[ 12 : Session title ]`. Contacts never see this header.
Use `/s 12` to return to a running session. New prompts there wait behind the current one;
`/steer` bypasses that queue. Background processes close when their queues drain.

- Sessions are stored under **`/workspace/data/pi-sessions`**.
- Each cronjob runs in its own background session, even when other jobs are running.
- Your active chat and pending questions stay open. Results arrive independently.

### Temporary provider limits

If a manual prompt hits a recognized usage or rate limit, pi.lot notifies you once and
retries silently in the same session at the next five-minute marks (12:55, 13:00, …).
It announces when work resumes. Use `/stop` in that session to cancel or `/async`
to work elsewhere while waiting. This also applies to `/btw`, but not to cronjobs or
other inbox prompts. Pending retries do not survive a bot restart.

### Automatic session reset after inactivity

By default, pi.lot starts a fresh session after **6 hours** without any chat activity — exactly as if you had sent `/new` yourself (including the session header). The countdown restarts with every message you send and after every completed answer.

- A running answer is never interrupted; the reset happens only while the bot is idle.
- Set `PILOT_SESSION_TIMEOUT_MINUTES=120` for a 2-hour timeout, or `-1` to keep sessions active forever (previous behavior).

---

## Cronjobs

Want pi to remind you regularly or handle recurring tasks? Just ask:

> "Create a cronjob: every weekday at 8 AM, summarize my todo list."
> "Run the weekly report now."
> "Show my cronjobs."

pi creates the task, saves it in **`/workspace/data/cronjobs.json`**, and handles execution. No manual setup needed.

---

## Acknowledgements

pi.lot is built on top of the excellent [pi Coding Agent](https://github.com/earendil-works/pi/tree/main/packages/coding-agent). A huge **thank you** to **Earendil Works** for developing this impressive AI coding harness!
