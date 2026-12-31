# pi.lot for Android · 0.5.0 preview (version code 17)

The Android app connects directly to your pi.lot backend. No Telegram account,
bot token or chat ID is needed.

## Install the app

Choose the **0.5.0** download for your phone (Android 9 or later).

| Your installation | Download |
|---|---|
| New install, 0.3.9 or a standard 0.4.x APK | [Download pi.lot 0.5.0](https://github.com/oliverruoff/pi.lot/raw/refs/heads/main/android/dist/pi.lot-0.5.0.apk) |
| 0.4.0 or any update marked `from-0.4.0` | [Download the 0.4.0-compatible update](https://github.com/oliverruoff/pi.lot/raw/refs/heads/main/android/dist/pi.lot-0.5.0-from-0.4.0.apk) |

Open the APK and tap **Install** or **Update**. Both files contain the same
app. The 0.4.0 preview used a different signing key, so Android requires
the matching update. **Keep the existing app installed** to preserve your
pairing and local history. If Android reports a signature conflict, check
which APK you downloaded. [SHA-256 checksums](dist/SHA256SUMS)

Update the pi.lot backend too. The companion image contains the sign-in logic
and agent instructions. The APK alone cannot update them.

### Build it yourself

Use JDK 17 and Android SDK 35 with `ANDROID_HOME` set. From `android/` run
`./gradlew assemblePreview` (`.\gradlew.bat assemblePreview` on Windows).
The APK is in `app/build/outputs/apk/preview/app-preview.apk`. This minified,
non-debuggable preview uses your local debug signing key. Keep that key
for updates to your own builds.

## Google

After pairing, open **Menu → Google account**. Review the permissions, tap
**Connect** and choose your account in Google's Android dialog. Reading Gmail
and calendar events is preselected. Sending mail, editing events, contacts and
Drive files are optional. The connected address and granted permissions appear
in the app. Try asking “What meetings do I have tomorrow?”

Use **Reconnect** to apply changed permissions. **Disconnect** removes the
local grant and asks Google to revoke it. To switch accounts, disconnect first.
Each pi.lot server connects to one account shared by its owner’s sessions.
Keep different owners on separate servers with separate workspaces and keys.
Only connect a trusted server. It can act while your phone is offline. Google
Drive access covers files created by or authorized for pi.lot.

### One-time server setup

Use a dedicated [Google Cloud project](https://console.cloud.google.com/projectcreate).
You can use the same project for multiple private instances.

1. Enable the [Gmail](https://console.cloud.google.com/apis/library/gmail.googleapis.com),
   [Calendar](https://console.cloud.google.com/apis/library/calendar-json.googleapis.com),
   [Drive](https://console.cloud.google.com/apis/library/drive.googleapis.com) and
   [People](https://console.cloud.google.com/apis/library/people.googleapis.com)
   APIs for the services you want.
2. Set up [Google Auth Platform](https://console.cloud.google.com/auth/overview)
   with the app name and support email. For personal accounts choose **External**.
   In **Testing**, add each account under **Audience → Test users**.
   [Google's seven-day limit](https://developers.google.com/identity/protocols/oauth2#expiration)
   applies to refresh tokens in external testing. Reconnect when required.
3. Under **Data Access** declare `openid`, `userinfo.email` and the scopes you
   offer under `https://www.googleapis.com/auth/`: `gmail.readonly`, `gmail.send`,
   `calendar.events.readonly`, `calendar.events`, `drive.file` and `contacts.readonly`.
4. In [Clients](https://console.cloud.google.com/auth/clients), create an **Android**
   client for package `dev.pilot.chat` with the signing certificate SHA-1 below.
   Create both if your phones use different builds. For a self-built APK use
   your own signing certificate. See [Google's Android instructions](https://developer.android.com/identity/authorization).

   | APK | Certificate SHA-1 |
   |---|---|
   | Standard | `60:14:AE:92:CD:E2:71:FD:FE:F0:6D:B5:CE:E2:CC:06:13:E0:F4:4B` |
   | from-0.4.0 | `71:E2:ED:B5:E5:9C:67:B3:BC:B9:FA:28:0E:F8:BB:AA:18:6B:53:78` |

5. In that same project create a **Web application** client for the server.
   Leave redirect URIs and JavaScript origins empty. Download its JSON privately.
   Import it into each running companion container, changing the filename
   and container name as needed. Keep this file outside the repository and
   agent workspace. Never paste the contents into chat.

   ```sh
   docker exec -i pi-lot python -m companion google-setup < client_secret.json
   ```

Reopen **Google account** on the phone. No server restart or public callback
URL is needed. The server stores its credentials and tokens encrypted in
`companion-google.bin` using the instance's vault key. The agent receives
requested results through the companion. Message contents and calendar data
used in the conversation may appear in chat history.

An existing IMAP app password remains independent. Once OAuth works, remove
the old Gmail settings from your deployment, recreate the container and revoke
the old app password in Google if you no longer need it.

## Connect over Tailscale

1. Sign the server and phone into the same tailnet. Enable MagicDNS and
   HTTPS. Install Git and start Docker on the server.
2. In the pi.lot checkout, run **`./deploy.sh setup`**. Press Enter for
   **Android**. The wizard starts the backend and offers to configure
   [Tailscale Serve](https://tailscale.com/kb/1312/serve) when the CLI is
   available. Type **y** to approve. It reuses a matching private route or
   offers an unused HTTPS port from 8443–8445. Allow the phone to reach
   that port in your tailnet.
3. In pi.lot tap **Scan QR code**. Check the server name and port,
   then tap **Connect**. If the scanner is unavailable, paste the whole
   line below the QR code into **Server URL** or enter the two fields
   separately. The scanner uses Google Play services. Manual entry works
   without it. Each code works once for three minutes.
4. Choose **Set up AI provider** or send `/connect` to sign in and
   choose a model. You can allow notifications after pairing.

To get a fresh code or pair another phone, run **`./deploy.sh pair`**.
If you also chose Telegram, send `/start` privately to your bot first.
You can then request just the code with `/pair` in that chat.

**Using your own HTTPS proxy** — Forward WebSocket upgrades to
`http://127.0.0.1:8765`. Run `./deploy.sh pair https://your-server.example`
with the actual address to generate the QR code. Keep the unencrypted
upstream private. If Tailscale is unavailable and you have no proxy yet,
configure HTTPS before connecting the app.

**Lost a phone?** Run **`./deploy.sh unpair`** to revoke every device and
pending code. With Telegram enabled you can also send `/unpair` in the
owner chat to revoke all phones and restore Telegram delivery. Local sign-out
only clears that phone's credentials and cache. Every paired phone has full
agent access.

## Manual Docker

For Android alone write `PILOT_MODE=android` in `.env`. For both clients
set `PILOT_MODE=both` and supply `TELEGRAM_BOT_TOKEN`.

```sh
docker build -t pi-lot:latest .
docker build -f companion/Dockerfile --build-arg BASE=pi-lot:latest -t pi-lot:companion .
docker run -d --name pi-lot --restart unless-stopped --env-file .env \
  -v "$PWD/workspace:/workspace" -v pi-lot-vault-keys:/var/lib/pilot-keys \
  -p 127.0.0.1:8765:8765 pi-lot:companion
```

Give each instance its own key volume and port. Use `./deploy.sh pair` after
startup, or request a code without QR via `docker exec pi-lot python -m companion pair`.

## Chat and commands

- At the newest message, start a fresh upward drag. The circle above the
  composer fills as the conversation lifts. Pull back or release early to
  cancel. Filling the circle sends `/new` once and keeps your unsent draft.
  Scrolling down through older messages cannot trigger it.
- The default airfield in **Appearance** runs a seamless 96-second loop at
  24 fps. The windsock, clouds, airship and light move independently. Custom
  photos and the solid background stay still.
- Each bubble shows the time first, followed by a smaller pi session number.
  Tap the pilot header to switch sessions, or tap an agent reply from another
  session and confirm the switch. On screens at least 650 dp wide,
  a sidebar shows the latest 50 sessions.
- Open **Menu → Cronjobs** to view schedules (container time), prompts and
  enabled state. The list is read-only and fetched from the companion each time.
  Long-press a bubble to copy or share it. Markdown tables work in chat
  and in agent views. Swipe a wide
  table sideways to see its other columns. Copying preserves the Markdown.
- If the connection drops, the send arrow changes to **Reconnect**.
  Tap it to retry immediately. The text stays in the editor while reconnecting;
  tap the send arrow once connected to submit it.
- The keyboard stays open when you send. You can start typing the next message
  right away. If the send fails, the previous text returns above the new draft.
  Prompts waiting behind another request appear in gray with a clock icon
  until processing starts.
  Incoming messages leave your reading position alone when you scroll up.
  A floating date follows the top visible message. Tap **↓** to return to the end.
- Open **⋮ → Search chat** to search the loaded history, including file names,
  captions and quoted questions. The arrows step through matching messages,
  newest first. Matches are literal substrings by default. **Match case**
  requires matching case; **Whole words** excludes matches inside larger words.
  The first matching cell in a wide Markdown table scrolls into view.
  Closing search preserves the message draft.
- The menu beside the input searches bridge commands and pi's installed
  commands, templates and skills. Type `/` to see suggestions above the keyboard.
  Keep typing to filter by command or alias. Tap a command to run it, or
  complete its arguments in the editor. You can also type `/new`, `/s 4`,
  `/model` or `/connect` directly. When unambiguous, `/oai` expands to `/skill:oai` for an installed
  skill named `oai`. Unknown slash commands pass through to pi. Questions
  and configuration prompts can be answered in the app. A selection or
  confirmation appears in the app with its question after submission to pi.
  The companion skips configuration dialogs, cancellations and custom free-text
  answers when recording these choices.
- The temporary bubble streams progress, tool status
  and answer. The final reply replaces it. The pilot animates on the display
  frame clock and sleeps after 90 seconds of inactivity. **Appearance**
  controls the background, text size and VT323 font (see VT323-OFL.txt).
- Attachments support 10 MiB upload and 20 MiB download. Type an optional caption
  before picking a file. The sending phone caches the accepted upload and shows
  the image, the first PDF page or a file card. When a sent photo is missing
  from the cache, viewing it in the foreground can fetch it again (up to 10 MiB).
  Other files show their size before download. Tap to download, tap the progress
  ring to cancel, or tap a completed file to export it. Long-press a cached file
  to share it. Files sent to contacts are excluded. Android can evict private
  cache files and signing out clears them. After switching to Android only,
  older Telegram attachments remain accessible if the phone has a cached
  copy. Other Telegram files are marked **Available only in Telegram**.

## Notifications

Android-only mode always delivers to the app. With both clients enabled,
use `/toggle` in the paired app or the owner's private Telegram chat. The
server remembers one choice for all sessions and paired devices. You can
also check the active channel in **Notifications**.

| Command | Effect |
|---|---|
| `/toggle` | Switch to the other channel. |
| `/toggle app` | Deliver replies and files to the app. A paired device is required. |
| `/toggle telegram` | Restore Telegram delivery (default). The app stays in sync without chat alerts. |
| `/toggle status` | Show the current channel without changing it. |

In Telegram mode the bot mirrors Android prompts with a phone marker. In app
mode it sends no new prompts, progress, replies or owner attachments to
Telegram. The existing Telegram history stays intact. App-only messages
remain in the shared pi session and app history; switching back does not
replay them. Telegram still accepts `/toggle`, `/pair` and `/unpair` and
confirms those commands there. Messages explicitly sent to registered
contacts are unaffected. Alert filtering requires version 0.3.2 or later on every phone.

The default has no ongoing connection notification. While Android allows the
socket to run, replies arrive directly. A persisted JobScheduler task checks
for missed replies roughly every 15 minutes if the service has stopped or the
live connection has received no events for at least a minute. Network failures
request a retry with Android’s backoff policy. Android
14+ requires `ACCESS_NETWORK_STATE` for this network-dependent job. A rejected
job leaves the live chat connected. Doze,
battery restrictions and VPN outages can extend this delay. After a force-stop,
open the app again. There is no external push service.

In app mode, each successful server startup adds one `pi.lot started` message.
Reconnecting does not create another one. Replies share one standard Android notification. Expand it to
see earlier replies with their session numbers, newest first.
Opening the app clears it and suppresses further chat notifications while
visible. Switching to Telegram clears the app notification on the next sync.
For quicker background
delivery, **Notifications → Instant background delivery** enables a
foreground service. Android requires a service notification in this mode;
it has a separate channel. In this mode the app asks Android to restart the
service if its process is killed. Delivery at an exact time is not guaranteed.

## Browser and logins

- The bundled `browser-control` skill streams the selected Playwright page
  and shows pointer motion and clicks. Other browser scripts are independent.
  Drag the preview, tap to enlarge, zoom, switch tabs, or minimize and reopen
  via **Live**. Take control to tap, scroll or type. Return control explicitly.
  For a CAPTCHA or MFA, complete the challenge yourself and resume the agent.
  A disconnect while you have control closes that page.
- Tabs belong to the originating pi session. Saved cookies and local storage
  are separated by session file and browser profile name. Use **×** for one
  tab or check the box to close all its profile's tabs and delete the saved
  browser data. The agent can use `--page ID close` and `--page ID close-session`.
  With no viewers, idle pages can close after 15 minutes.
- With `request-login`, check the HTTPS address in the secure dialog and
  tap **Sign in**. pi.lot fills supported forms, advances through username
  and password steps, and returns control automatically when the form closes.
  Follow any verification prompts yourself. **Take control** stops automation.
  If you take over, finish signing in and return control manually.
- **Save in pi.lot vault** lets the agent sign in again without asking.
  This also applies to existing vault entries. With a single account for
  the exact HTTPS origin (host and port), pi.lot uses it automatically on
  a login request. With several accounts, choose one in the app. Delete
  an entry in the vault to stop reuse. This does not sign out an existing
  browser session.
- **Password vault** requires device unlock. You can search, reveal, add,
  update and delete credentials. The vault locks when the app pauses or after
  two minutes. Android blocks screenshots of login dialogs, the vault and
  the live browser during manual control. `login_vault` returns matching usernames
  and allows the agent to propose a save or update with your approval.
  Passwords typed in ordinary chat can be retained in Telegram and pi history.
  Prefer the secure login dialog.

## Agent views and storage

Chat renders Markdown and basic HTML. The optional `render_ui` tool creates
inline or draggable HTML/Markdown views (up to 16 per session, 65,536
characters each). Switch sessions to hide and restore them; **×** deletes
the view. HTML runs in a sandboxed iframe with local CSS and JavaScript,
network and file access blocked, and no native bridge. Recent hidden views
keep their state in memory. After eviction or an app restart the original
document reloads. When using Telegram, the agent should include a text summary there.

`PILOT_DATA_DIR/companion.sqlite` holds up to 200 recent messages, device
token hashes, the delivery choice, file references and saved views. In app
mode the server keeps an attachment snapshot with its message instead of
uploading it to Telegram. Snapshots expire with the message. Recording starts at activation.
The phone stores its access token and up to 50 recent messages (up to 4,096
characters of text and 4,096 of caption or quoted question per message)
in encrypted preferences. Protect the workspace, including
browser data, and its backups.

The server stores encrypted credentials in `companion-vault.bin` under
`PILOT_DATA_DIR`. Back up `vault.key` from the `pi-lot-vault-keys` volume
separately. A workspace backup alone cannot restore the vault. Keep the
same volume on upgrades. Only pair trusted devices and use a trusted server,
agent and website. The server can decrypt passwords, and the agent can use
an authenticated browser. A paired device has full owner access.

## Device checks

In Android-only mode, ask for a Markdown table and send a follow-up while
pi is working. Check that the clock disappears when the next prompt starts.
Lock the phone while pi is working and check for the reply notification.

With both clients enabled, send `/toggle app` and ask for a Markdown table. Check the table in the
app and confirm that the bot sent nothing to Telegram. Lock the phone,
send a prompt from Telegram Desktop and check for a pi.lot notification.
Disconnect Tailscale, let a reply finish, reconnect and check for a single
catch-up notification. Send `/toggle telegram` and verify the next reply
arrives in Telegram without an app alert. Test `/unpair` while connected.
Confirm that Telegram still works.
For automated emulator checks use `./gradlew connectedDebugAndroidTest` on a
test device. The suite covers message insertion, keeping the editor focused,
slash suggestions, previews, transfer cancellation, saved choices, search,
scroll dates, notifications and interactive views. To test an upgrade, install
the previous preview, pair it, send a file and run
`adb install -r app/build/outputs/apk/preview/app-preview.apk`. Check the
pairing, cached file and delivery channel before sending another message.

## Remove

Revoke devices with `./deploy.sh unpair` before removing Android access.
To switch to Telegram only, run `./deploy.sh setup` and choose **2**.
Remove the dedicated Serve route if applicable. Check `tailscale serve status`
first and use `tailscale serve --https=8443 off` only if that specific listener
is dedicated to pi.lot. Substitute the actual port. Uninstall the APK.
Optionally delete `companion.sqlite` after shutdown. Retain the vault file and
its key if you need the logins later. The main image can build and run with
both `android/` and `companion/` deleted.
