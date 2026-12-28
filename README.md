<p align="center">
  <img alt="pi.lot icon" src="pi.lot_icon.png" width="128">
</p>

<h1 align="center">pi.lot</h1>

<p align="center">
  Your personal AI assistant on Telegram and Android.
</p>

---

**pi.lot** connects the [pi Coding Agent](https://github.com/earendil-works/pi/tree/main/packages/coding-agent) to Telegram, the [native Android app](android/README.md), or both. You can chat with pi to write code, research topics and manage files.

Telegram is the default. Android can run independently or share the same sessions and queues with Telegram. In the [Android chat](android/README.md#chat-and-commands), type `/` for command suggestions or use **⋮ → Im Chat suchen** to search recent messages, file captions and answers to agent questions.

## Contents

- [What does pi.lot do?](#what-does-pilot-do)
- [How it works](#how-it-works)
- [Quick Start](#quick-start)
- [Important Settings](#important-settings)
- [Bundled Skills](#bundled-skills)
- [Adding Custom Skills](#adding-custom-skills)
- [Telegram Commands](#telegram-commands)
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
| `pilot/app.py` | Wires components together and routes Telegram updates |
| `pilot/commands.py` | Defines slash commands, aliases, help, buttons and menu entries |
| `pilot/queue.py` | Runs prompts and session changes in order, handles stop and retries |
| `pilot/sessions.py` | Lists, switches and remembers sessions; handles idle timeouts |
| `pilot/events.py` | Translates pi events into reply updates |
| `pilot/replies.py` | Owns the current reply, typing indicator, Telegram edits and final delivery |
| `pilot/extension_ui.py` | Handles interactive questions and callbacks |
| `pilot/inbox.py`, `pilot/outbox.py` | Read scheduled prompts and deliver queued Telegram messages |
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

For **Android without Telegram**, set `PILOT_ANDROID_ONLY=1` in `.env` and follow the [Android setup and local pairing guide](android/README.md#connect-over-tailscale). No Telegram token or IDs are required.

The steps below use **Telegram**. Get a [bot token](https://core.telegram.org/bots/tutorial#obtain-your-bot-token) from [@BotFather](https://t.me/botfather). For both clients, also set `PILOT_COMPANION=1` and follow the Android guide.

### Option 1: Using `deploy.sh` (recommended)

```bash
# 1. Clone the repo
git clone https://github.com/oliverruoff/pi.lot.git
cd pi.lot

# 2. Edit environment variables
cp .env.example .env
# Uncomment TELEGRAM_BOT_TOKEN in .env and enter your token

# 3. Start
./deploy.sh
```

The script builds the Docker image, starts the container, and makes sure your data is preserved.

### Option 2: Manual Docker

```bash
# 1. Clone repo and edit .env (see above)
git clone https://github.com/oliverruoff/pi.lot.git
cd pi.lot
cp .env.example .env
# Uncomment TELEGRAM_BOT_TOKEN and enter your token

# 2. Build and start
docker build -t pi-lot .
docker run -d \
  --name pi-lot \
  --env-file .env \
  -v "$PWD/workspace:/workspace" \
  --restart unless-stopped \
  pi-lot
```

Your bot is now live. Message it on Telegram — you are automatically the first and only authorized user.

### Important: Persist Your Data

Make sure to mount the `/workspace` directory as a volume (see examples above). It contains:

- Your pi sessions (conversation history)
- Your `BEHAVIOR.md` prompt
- Your personal skills
- Saved memories
- Cronjobs and received files

Without this volume, all data is lost when the container restarts.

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
| `TELEGRAM_BOT_TOKEN` | Required for Telegram, including when using both clients |
| `PILOT_COMPANION=1` | Add Android alongside Telegram |
| `PILOT_ANDROID_ONLY=1` | Enable Android on its own. This requires the companion image and disables Telegram. |

### Model & AI Provider (at least one required)

pi needs access to an AI model to respond. You can use any model supported by the pi Coding Agent. Check the [pi documentation](https://github.com/earendil-works/pi/tree/main/packages/coding-agent) from Earendil Works for the list of supported providers and their required environment variables.

> **Tip:** You can also set `PI_ARGS=--model <provider>/<model>` to choose a specific model. If omitted, pi picks a sensible default.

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
| **gmail-access** | Reads and searches your Gmail emails | `GMAIL_EMAIL`, `GMAIL_APP_PASSWORD` |
| **home-assistant** | Controls your smart home (devices, automations) | `HOME_ASSISTANT_TOKEN` (optional `HOME_ASSISTANT_URL`) |
| **cronjobs** | Creates scheduled tasks and reminders | None |
| **browser-control** | Controls a browser (open pages, screenshots, clicks) | None |
| **backup-n-restore** | Sends portable backups through Telegram and safely restores them | None |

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

## Telegram Commands

pi.lot understands a few direct commands. Just type them in the chat:

| Command | Function |
|---------|----------|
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

All other commands (e.g. `/login`, `/model`, `/settings`, `/skill:name`) are forwarded directly to pi.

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


### Connect and select a model in Telegram

Provider credentials, model and thinking are optional at startup. Run `/connect`
(or `/connect openrouter` / `/connect openai-codex`) in the authorized private
Telegram chat. The routine connects the provider, shows available models as
paged buttons and then shows the model's supported thinking levels. OpenRouter uses an API key;
`openai-codex` uses pi's native OpenAI subscription OAuth login. Choose the
headless device-code login for a remote container: tap **Code kopieren** in Telegram,
then paste the code on the OpenAI page. Alternatively, paste the full callback URL
when using browser login. `/cancel` cancels a dialog; device login expires after
at most five minutes.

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
selected through Telegram, pi.lot saves both in pi's settings and restores that
selection across new sessions, session switches and process restarts. Saved
selections take precedence over startup flags until another selection is made.
