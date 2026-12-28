# pi.lot for Android · 0.3.9 preview (version code 12)

The native client in `android/` connects to the WebSocket adapter in
`companion/`. Copy `.env.example` to `.env` for a new server. Choose one mode.

- **Android only** — Set `PILOT_ANDROID_ONLY=1` on its own line. Omit
  `PILOT_COMPANION` and the Telegram bot token. No Telegram IDs are required.
- **Android and Telegram** — Set `PILOT_COMPANION=1` and
  `TELEGRAM_BOT_TOKEN`. Both clients share the same sessions and queue.

## Connect over Tailscale

1. Sign the server and phone into the same tailnet. Allow the phone to
   reach the server on TCP 8443. Enable MagicDNS and HTTPS in Tailscale.
2. From the repository root, run `BRANCH=feat/android-companion ./deploy.sh`
   for this preview. The script pulls the specified branch, builds the
   companion image and publishes `127.0.0.1:8765` on the host. In Android-only
   mode a failed companion build cancels deployment before stopping the
   existing container. For a manual build and start, run
   ```sh
   docker build -t pi-lot:latest .
   docker build -f companion/Dockerfile --build-arg BASE=pi-lot:latest -t pi-lot:companion .
   docker run -d --name pi-lot --restart unless-stopped --env-file .env \
     -v "$PWD/workspace:/workspace" -v pi-lot-vault-keys:/var/lib/pilot-keys \
     -p 127.0.0.1:8765:8765 pi-lot:companion
   ```
   Keep the upstream private. It uses plain WebSockets behind the TLS proxy.
   Give each instance its own key volume and port.
3. Check `tailscale serve status` for existing routes. With 8443 available,
   run `tailscale serve --bg --https=8443 http://127.0.0.1:8765` on the host.
   Enter the printed `https://…ts.net:8443/` URL in the app. Use Serve
   only within your tailnet. Leave unrelated routes, including 443, intact.
4. Build with JDK 17, Android SDK 35 and `ANDROID_HOME` set. From `android/`
   run `./gradlew assemblePreview` (`.\gradlew.bat assemblePreview` on Windows).
   Install `app/build/outputs/apk/preview/app-preview.apk` on Android 9+.
   This minified, non-debuggable personal preview uses the local debug
   signing key. Keep that key for updates; use a release key for distribution.
5. Allow notifications. In Android-only mode, run
   `docker exec pi-lot python -m companion pair` on the server. With Telegram
   enabled, send `/pair` in the owner's private bot chat. Enter the HTTPS URL
   and one-time code in the app within three minutes. Use `/connect` in
   the app to configure a model provider if needed.

   Every paired phone has full agent access. To revoke **all** devices, run
   `docker exec pi-lot python -m companion unpair` in Android-only mode or send
   `/unpair` in Telegram. The latter restores Telegram delivery. Local sign-out
   only clears that phone's credentials and cache.

   To update a paired phone, install the new APK over the previous version
   using the same signing key. Keep the existing app data and update the
   server too so it can report when each queued prompt starts.

## Chat and commands

- At the newest message, start a fresh upward drag. The circle above the
  composer fills as the conversation lifts. Pull back or release early to
  cancel. Filling the circle sends `/new` once and keeps your unsent draft.
  Scrolling down through older messages cannot trigger it.
- The default airfield in **Darstellung** runs a seamless 96-second loop at
  24 fps. The windsock, clouds, airship and light move independently. Custom
  photos and the solid background stay still.
- Each bubble shows the time first, followed by a smaller pi session number.
  Tap the pilot header to switch sessions, or tap an agent reply from another
  session and confirm the switch. On screens at least 650 dp wide,
  a sidebar shows the latest 50 sessions.
- Open **Menü → Cronjobs** to view schedules (container time), prompts and
  enabled state. The list is read-only and fetched from the companion each time.
  Long-press a bubble to copy or share it. Markdown tables work in chat
  and in agent views. Swipe a wide
  table sideways to see its other columns. Copying preserves the Markdown.
- If the connection drops, the send arrow changes to **Erneut verbinden**.
  Tap it to retry immediately. The text stays in the editor while reconnecting;
  tap the send arrow once connected to submit it.
- The keyboard stays open when you send. You can start typing the next message
  right away. If the send fails, the previous text returns above the new draft.
  Prompts waiting behind another request appear in gray with a clock icon
  until processing starts.
  Incoming messages leave your reading position alone when you scroll up.
  A floating date follows the top visible message. Tap **↓** to return to the end.
- Open **⋮ → Im Chat suchen** to search the loaded history, including file names,
  captions and quoted questions. The arrows step through matching messages,
  newest first. Matches are literal substrings by default. **Groß-/Kleinschreibung**
  requires matching case; **Ganze Wörter** excludes matches inside larger words.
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
  frame clock and sleeps after 90 seconds of inactivity. **Darstellung**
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
  copy. Other Telegram files are marked **Nur in Telegram verfügbar**.

## Notifications

Android-only mode always delivers to the app. With both clients enabled,
use `/toggle` in the paired app or the owner's private Telegram chat. The
server remembers one choice for all sessions and paired devices. You can
also check the active channel in **Benachrichtigungen**.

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
delivery, **Benachrichtigungen → Direktempfang im Hintergrund** enables a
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
- With `request-login`, verify the exact HTTPS origin, fill the secure dialog
  and optionally select **Im pi.lot-Tresor merken**. Confirm the login in the
  browser. This flow keeps the password out of the model prompt and chat.
  A matching account can be reused. Complex forms may need manual interaction.
- **Passwort-Tresor** requires device unlock. You can search, reveal, add,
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

Revoke devices as described in step 5. To switch to Telegram only, remove
`PILOT_ANDROID_ONLY` and `PILOT_COMPANION` from `.env`, set
`TELEGRAM_BOT_TOKEN` and redeploy. Remove
the dedicated Serve route (`tailscale serve --https=8443 off` only if that
listener is dedicated to pi.lot). Uninstall the APK. Optionally delete
`companion.sqlite` after shutdown. Retain the vault file and its key if
you need the logins later. The main image can build and run with both
`android/` and `companion/` deleted.
