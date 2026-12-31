package dev.pilot.chat

import android.app.Notification
import android.app.NotificationManager
import android.app.job.JobScheduler
import android.content.ClipboardManager
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.pdf.PdfDocument
import android.text.Layout
import android.text.Spanned
import android.text.style.BackgroundColorSpan
import android.view.ViewGroup
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.width
import androidx.compose.material3.MaterialTheme
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.app.NotificationCompat
import androidx.core.content.FileProvider
import androidx.core.view.descendants
import androidx.test.platform.app.InstrumentationRegistry
import io.noties.markwon.core.spans.StrongEmphasisSpan
import io.noties.markwon.ext.tables.TableRowSpan
import kotlinx.coroutines.runBlocking
import okhttp3.Request
import okhttp3.WebSocket
import okio.ByteString
import org.json.JSONArray
import org.json.JSONObject
import org.junit.*
import org.junit.Assert.*
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

private class Wire : WebSocket {
    val sent = mutableListOf<JSONObject>()
    val uploads = mutableListOf<ByteString>()
    override fun cancel() {}
    override fun close(code: Int, reason: String?) = true
    override fun queueSize() = 0L
    override fun request() = Request.Builder().url("https://example.test/").build()
    override fun send(text: String) = true
    override fun send(bytes: ByteString) =
        if (bytes[0] == 'U'.code.toByte()) uploads.add(bytes) else sent.add(JSONObject(bytes.utf8()))
}

class ChatTest {
    @get:Rule val rule = createAndroidComposeRule<ComponentActivity>()
    private val context: Context get() = rule.activity
    private val wire = Wire()
    private val now = System.currentTimeMillis() / 1000
    private val instrument get() = InstrumentationRegistry.getInstrumentation()
    private val manager get() = context.getSystemService(NotificationManager::class.java)

    @Before fun init() {
        rule.runOnUiThread {
            ChatAlerts.channels(context)
            ChatAlerts.read(context)
            Chat.appAlertsAfter = 0
            Chat.visible = true
            Chat.active = 4
            Chat.sessions = mapOf(3 to "Music", 4 to "Flight planning")
            Chat.commands = listOf(
                Slash("/new", "", "New session", "", false),
                Slash("/oai", "", "OpenAI", "", true)
            )
            Chat.lines = listOf(
                Line(1, 3, "user", "What’s the weather forecast?", now - 130),
                Line(2, 3, "assistant", "**Zurich** · 17 °C, partly cloudy.", now - 118),
                Line(3, 4, "user", "Can you send me the flight plan?", now - 11),
                Line(4, 4, "assistant", "Sure. Here’s your **flight plan** for today.\n\n- Departure 10:40\n- Arrival 11:15", now - 4),
                Line(5, 4, "file", "Flight plan.pdf", now, 4500000)
            )
            Chat.socket = wire
            Chat.online = true
        }
    }

    @After fun reset() {
        rule.runOnUiThread {
            ChatAlerts.read(context)
            Chat.appAlertsAfter = 0
            Chat.androidOnly = false
            Chat.socket = null
            Chat.disconnected()
            Chat.lines = emptyList()
            Chat.input = ""
            Chat.visible = false
        }
    }

    private fun screen() {
        rule.setContent { MaterialTheme { Conversation {} } }
    }

    @Test fun pairingChecksQrAndRequiresConfirmation() {
        val url = "https://server.example.ts.net:8443/"
        val code = "0123456789abcdef"
        var scanned: String? = null
        var sent: Pair<String, String>? = null
        rule.setContent {
            MaterialTheme {
                Pairing(scan = { _, result -> result(scanned) }) { address, key -> sent = address to key }
            }
        }
        val scan = rule.onNodeWithText("Scan QR code")
        val confirm = rule.onNodeWithText("Connect")
        scan.performClick()
        rule.onNodeWithText("Scanner unavailable", substring = true).assertExists()
        for (invalid in listOf("http://server/", "https://user:pass@server/", "$url?key=x", "$url#secret")) {
            scanned = "$invalid $code"
            scan.performClick()
            rule.onNodeWithText("Invalid pi.lot code", substring = true).assertExists()
            confirm.assertIsNotEnabled()
        }
        scanned = "$url $code"
        scan.performClick()
        rule.onNodeWithText("Server · server.example.ts.net · Port 8443").assertExists()
        val masked = rule.onNodeWithText(code).fetchSemanticsNode().config
        assertTrue(SemanticsProperties.Password in masked)
        assertEquals("•".repeat(code.length), masked[SemanticsProperties.EditableText].text)
        assertNull(sent)
        confirm.performScrollTo().performClick()
        rule.runOnIdle { assertEquals(url to code, sent) }
    }

    @Test fun pairingAcceptsPasteAndManualEntry() {
        var sent: Pair<String, String>? = null
        rule.setContent { MaterialTheme { Pairing { address, key -> sent = address to key } } }
        val fields = rule.onAllNodes(hasSetTextAction())
        val confirm = rule.onNodeWithText("Connect")
        fields[0].performTextReplacement("https://server.example:8443/  0123456789ABCDEF")
        confirm.assertIsEnabled().performScrollTo().performClick()
        rule.runOnIdle { assertEquals("https://server.example:8443/" to "0123456789abcdef", sent) }
        fields[1].performTextReplacement("12345")
        confirm.assertIsNotEnabled()
        fields[0].performTextReplacement("https://home.example/chat")
        fields[1].performTextReplacement("0987654321fedcba")
        confirm.assertIsEnabled().performScrollTo().performClick()
        rule.runOnIdle { assertEquals("https://home.example/chat" to "0987654321fedcba", sent) }
    }

    @Test fun pairingOffersProviderSetupInFreshChat() {
        Chat.lines = listOf(Line(1, 4, "startup", "pi.lot started", now))
        Chat.commands = listOf(Slash("/connect", "", "Provider", "", false))
        screen()
        rule.onNodeWithText("Set up AI provider · /connect").performClick()
        rule.runOnIdle { assertEquals("/connect", wire.sent.last().getString("text")) }
    }

    private fun capture(name: String) {
        if (InstrumentationRegistry.getArguments().getString("captures") != "true") return
        rule.waitForIdle()
        val bitmap = instrument.uiAutomation.takeScreenshot()
        File(context.cacheDir, "$name.png").outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
        bitmap.recycle()
    }

    @Test fun pilotFrames() {
        val sheet = Bitmap.createBitmap(1400, 350, Bitmap.Config.ARGB_8888)
        val c = Canvas(sheet)
        repeat(4) { pose ->
            val pilot = Pilot(context.resources)
            val frame = Bitmap.createBitmap(350, 350, Bitmap.Config.ARGB_8888)
            val canvas = Canvas(frame)
            canvas.scale(350f / 1300, 350f / 1300)
            val samples = mutableSetOf<Int>()
            val crop = IntArray(85 * 130)
            repeat(60) { i ->
                pilot.draw(canvas, pose, 1_000_000_000L + i * 16_666_667L)
                frame.getPixels(crop, 0, 85, 25, 160, 85, 130)
                samples += crop.contentHashCode()
            }
            assertEquals(60, samples.size)
            c.drawBitmap(frame, 350f * pose, 0f, null)
        }
        File(context.cacheDir, "pilot.png").outputStream().use { sheet.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    @Test fun tappingAnotherSessionsReplyRequiresConfirmation() {
        screen()
        fun tapReply(prefix: String) {
            val point = rule.runOnIdle {
                val view = markdownViews().first { it.text.startsWith(prefix) }
                val xy = IntArray(2)
                view.getLocationInWindow(xy)
                androidx.compose.ui.geometry.Offset(xy[0] + 8f, xy[1] + view.lineHeight / 2f)
            }
            rule.onRoot().performTouchInput { click(point) }
        }
        tapReply("Sure")
        rule.onNodeWithText("Switch sessions?").assertDoesNotExist()
        rule.onNodeWithText("What’s the weather forecast?").performClick()
        rule.onNodeWithText("Switch sessions?").assertDoesNotExist()
        tapReply("Zurich")
        rule.onNodeWithText("Cancel").performClick()
        rule.runOnIdle { assertFalse(wire.sent.any { it.optString("op") == "message" }) }
        tapReply("Zurich")
        rule.onNodeWithText("Switch").performClick()
        rule.runOnIdle {
            assertEquals("/session 3", wire.sent.single { it.optString("op") == "message" }.getString("text"))
            assertEquals(4, Chat.active) // Wait for the server to confirm.
        }
    }

    @Test fun cronjobsMenuRequestsCurrentJobs() {
        screen()
        rule.onNodeWithContentDescription("Menu").performClick()
        rule.onNodeWithText("Cronjobs").performClick()
        rule.runOnIdle {
            assertEquals("cronjobs", wire.sent.last().getString("op"))
            Chat.cronjobs = JSONObject("""{"cronjobs":[{"name":"Weather","schedule":"@daily","enabled":false,"prompt":"Check weather"}]}""")
        }
        rule.onNodeWithText("Weather").assertIsDisplayed()
        rule.onNodeWithText("Disabled · @daily").assertIsDisplayed()
        rule.onNodeWithText("Check weather").assertIsDisplayed()
        rule.onNodeWithText("Close").performClick()
    }

    @Test fun googlePermissionsAndDisconnectAreExplicit() {
        screen()
        rule.onNodeWithContentDescription("Menu").performClick()
        rule.onNodeWithText("Google account").performClick()
        val status = JSONObject().put("clientId", "test.apps.googleusercontent.com").put("connected", false)
        rule.runOnIdle {
            assertEquals("googleStatus", wire.sent.last().getString("op"))
            Chat.google = JSONObject().put("google", status)
        }
        val gmail = rule.onNodeWithText("Read Gmail messages")
        val events = rule.onNodeWithText("Read calendar events")
        gmail.assertIsOn()
        events.assertIsOn()
        rule.onNodeWithText("Send email").assertIsOff()
        rule.onNodeWithText("Read contacts").assertIsOff()
        gmail.performScrollTo().performClick()
        events.performScrollTo().performClick()
        rule.onNodeWithText("Connect").assertIsNotEnabled()
        rule.onNodeWithText("Create, edit and delete events").performScrollTo().performClick()
        events.assertIsOn().assertIsNotEnabled()
        rule.onNodeWithText("Connect").assertIsEnabled()
        rule.runOnIdle {
            Chat.google = JSONObject().put("google", JSONObject(status.toString()).put("connected", true)
                .put("email", "sample@example.test").put("scopes", JSONArray().put("gmailRead")))
        }
        gmail.assertIsOn()
        events.assertIsOff()
        rule.onNodeWithText("Reconnect").assertIsEnabled()
        rule.onNodeWithText("Disconnect").performScrollTo().performClick()
        rule.onNodeWithText("Cancel").performClick()
        rule.runOnIdle { assertFalse(wire.sent.any { it.optString("op") == "googleDisconnect" }) }
        rule.onNodeWithText("Disconnect").performClick()
        rule.onNodeWithText("Disconnect account").performClick()
        rule.runOnIdle {
            assertEquals("googleDisconnect", wire.sent.last().getString("op"))
            assertFalse(wire.sent.any { it.optString("op") == "message" })
        }
    }

    @Test fun googleSetupShowsInstructionsInsteadOfAskingForSecrets() {
        screen()
        rule.onNodeWithContentDescription("Menu").performClick()
        rule.onNodeWithText("Google account").performClick()
        rule.runOnIdle { Chat.google = JSONObject().put("google", JSONObject().put("clientId", "")) }
        rule.onNodeWithText("Open setup guide").assertIsDisplayed()
        rule.onNodeWithText("Connect").assertDoesNotExist()
    }

    @Test fun googleRequestsOnlySelectedAccess() {
        val request = googleRequest("test.apps.googleusercontent.com", "sample@example.test", setOf("gmailRead", "drive"))
        assertTrue(request.isOfflineAccessRequested)
        assertTrue(request.optOutIncludingGrantedScopes)
        assertEquals("sample@example.test", request.account?.name)
        assertEquals(setOf("openid", "https://www.googleapis.com/auth/userinfo.email",
            "https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/drive.file"),
            request.requestedScopes.map { it.scopeUri }.toSet())
    }

    @Test fun commandsAndStatus() {
        screen()
        rule.onAllNodesWithText("#4").assertCountEquals(3)
        capture("chat")
        rule.onNodeWithContentDescription("Open commands").performClick()
        rule.onNodeWithText("Commands & skills").assertIsDisplayed()
        rule.onNodeWithText("/oai").performClick()
        rule.onNodeWithTag("message").assertTextEquals("/oai ")
        rule.onNodeWithTag("message").performTextInput("Hello")
        rule.onNodeWithTag("message").assertTextEquals("/oai Hello")
        rule.onNodeWithContentDescription("Send").performClick()
        rule.runOnIdle {
            val prompt = wire.sent.last()
            assertEquals("/oai Hello", prompt.getString("text"))
            Chat.ack(JSONObject().put("request", 99999).put("queued", true))
            assertTrue(Chat.pending)
            Chat.ack(JSONObject().put("request", prompt.getLong("request")).put("queued", true))
            assertTrue(Chat.input.isEmpty())
            assertFalse(Chat.pending)
            Chat.lines += Line(0, 4, "draft", "Checking the flight plan…", now, phase = "thinking")
        }
        rule.onNodeWithText("Checking the flight plan…").assertIsDisplayed()
        rule.onNodeWithText("Thinking", substring = true).assertDoesNotExist()
        rule.onNodeWithText("Queued").assertDoesNotExist()
    }

    @Test fun androidOnlyHidesTelegramCommandsAndDeliveryHints() {
        val commands = listOf("/toggle", "/adduser", "/users", "/removeuser")
        rule.runOnUiThread {
            Chat.commands += commands.map { Slash(it, "", "Telegram", "", false) }
            Chat.lines = listOf(Line(99, 4, "file", "Archive.zip", now, Attachments.maxSize + 1))
            ChatAlerts.delivery(context, JSONObject().put("androidOnly", true))
            assertEquals(listOf("/new", "/oai"), Chat.availableCommands.map { it.name })
        }
        screen()
        rule.onNodeWithText("Download limit: 20 MiB", substring = true).assertIsDisplayed()
        rule.onNodeWithText("Telegram", substring = true).assertDoesNotExist()
        rule.onNodeWithContentDescription("Menu").performClick()
        rule.onNodeWithText("Notifications").performClick()
        rule.onNodeWithText("Instant background delivery").assertIsDisplayed()
        rule.onNodeWithText("/toggle", substring = true).assertDoesNotExist()
        rule.runOnIdle {
            ChatAlerts.delivery(context, JSONObject().put("appAlertsAfter", -1))
            assertFalse(Chat.androidOnly)
            assertEquals(Chat.commands, Chat.availableCommands)
        }
        rule.onNodeWithText("Active: Telegram · Switch with /toggle").assertIsDisplayed()
    }

    private fun queuedPrompt(id: String, text: String, session: Int = 4) =
        JSONObject().put("queueId", id).put("session", session).put("role", "user").put("text", text).put("ts", now)

    @Test fun queuedPromptsFollowTheDraftAndStartById() {
        val text = "Please check wind conditions too."
        val first = queuedPrompt("a", text)
        val second = queuedPrompt("b", text)
        val waiting = JSONObject().put("session", 4).put("waiting", 1).put("queuedPrompt", first)
        val draft = Line(0, 4, "draft", "Checking the flight plan…", now, phase = "thinking")
        rule.runOnUiThread {
            Chat.append(draft)
            Chat.input = text
            Chat.send(text, fromInput = true)
            assertTrue(Chat.updateQueue(waiting))
            assertTrue(Chat.updateQueue(waiting))
            assertTrue(Chat.pending)
            Chat.ack(JSONObject().put("queued", true).put("request", wire.sent.single().getLong("request")))
            assertFalse(Chat.pending)
            assertTrue(Chat.lines.none { it.text == text })
            assertEquals(draft, Chat.timeline.dropLast(1).last())
        }
        screen()
        val label = "Queued"
        rule.onNodeWithText(label).assertIsDisplayed()
        rule.onNodeWithText(text).assertIsDisplayed()
        rule.onNodeWithText(draft.text).assertIsDisplayed()
        capture("queue")

        val keys = rule.runOnIdle {
            Chat.input = "Next draft"
            Chat.updateQueue(waiting.put("waiting", 2).put("queuedPrompt", second))
            Chat.timeline.takeLast(2).map { it.bubble }
        }
        assertNotEquals(keys[0], keys[1])
        rule.onAllNodesWithText(text).assertCountEquals(2)
        rule.onAllNodesWithText(label).assertCountEquals(2)
        rule.runOnIdle {
            Chat.append(draft.copy(id = 6, role = "assistant", text = "Checked."))
            Chat.append(Line(first.put("id", 7)))
            assertEquals(keys, Chat.timeline.takeLast(2).map { it.bubble })
            assertEquals(1, Chat.lines.count { it.text == text })
            assertFalse(Chat.lines.last().snapshot().has("queueId"))
        }
        rule.onNodeWithText(label).assertIsDisplayed()
        rule.onAllNodesWithText(text).assertCountEquals(2)
        rule.runOnIdle {
            Chat.append(Line(second.put("id", 8)))
            assertEquals(keys, Chat.lines.takeLast(2).map { it.bubble })
            assertEquals("Next draft", Chat.input)
        }
        rule.onNodeWithText(label).assertDoesNotExist()
        rule.onAllNodesWithText(text).assertCountEquals(2)
    }

    @Test fun reconnectReplacesQueuedPromptsAndStopOnlyCancelsListedIds() {
        val history = JSONArray().put(Line(10, 4, "user", "Already sent", now).snapshot())
        val draft = JSONArray().put(Line(0, 4, "draft", "Running…", now).snapshot())
        val queue = JSONArray().put(queuedPrompt("a", "First")).put(queuedPrompt("b", "Another session", 3))
        val packet = JSONObject().put("history", history).put("drafts", draft).put("queuedPrompts", queue)
        rule.runOnIdle {
            assertEquals(1, Chat.restoreHistory(packet).size)
            val keys = Chat.timeline.takeLast(2).map { it.bubble }
            assertEquals(2, Chat.lines.size)
            Chat.disconnected()
            assertEquals("Already sent", Chat.timeline.single().text)
            Chat.restoreHistory(JSONObject().put("history", history).put("drafts", draft))
            Chat.restoreQueue(JSONObject().put("views", JSONArray()).put("queuedPrompts", queue))
            assertEquals(keys, Chat.timeline.takeLast(2).map { it.bubble })
            Chat.updateQueue(JSONObject().put("waiting", 0).put("session", 4).put("cancelled", JSONArray().put("a")))
            assertEquals(listOf("Already sent", "Running…", "Another session"), Chat.timeline.map { it.text })
            Chat.restoreHistory(JSONObject().put("history", history))
            assertEquals("Already sent", Chat.timeline.single().text)
        }
    }

    @Test fun sessionPullReversesCancelsAndStartsOnceAtThreshold() {
        rule.runOnUiThread { Chat.input = "Draft" }
        screen()
        val list = rule.onNodeWithTag("timeline")
        val indicator = rule.onNodeWithTag("sessionPull")
        fun drag(y: Int) = list.performTouchInput { moveBy(Offset(0f, y.dp.toPx()), 100) }
        fun progress() = rule.onNode(SemanticsMatcher.keyIsDefined(SemanticsProperties.ProgressBarRangeInfo),
            useUnmergedTree = true).fetchSemanticsNode().config[SemanticsProperties.ProgressBarRangeInfo].current
        list.performTouchInput { down(center) }
        drag(-80)
        indicator.assertIsDisplayed()
        val initial = progress()
        assertTrue(initial > 0f && initial < 1f)
        capture("session-pull")
        drag(32)
        assertTrue(progress() < initial)
        drag(48)
        indicator.assertDoesNotExist()
        list.performTouchInput { up() }
        list.performTouchInput { down(center) }
        drag(-72)
        indicator.assertIsDisplayed()
        list.performTouchInput { up() }
        indicator.assertDoesNotExist()
        rule.runOnIdle { assertTrue(wire.sent.isEmpty()) }

        list.performTouchInput { down(center) }
        drag(-80)
        drag(-66)
        rule.runOnIdle { assertEquals("/new", wire.sent.single().getString("text")) }
        drag(100)
        drag(-130)
        list.performTouchInput { up() }
        indicator.assertDoesNotExist()
        rule.runOnIdle {
            assertEquals(1, wire.sent.size)
            assertEquals("Draft", Chat.input)
        }
    }

    @Test fun scrollingToTheEndOfflineAndSearchCannotStartSessions() {
        rule.runOnUiThread { Chat.lines = List(48) { Line(it + 1L, 4, "user", "Line $it", now) } }
        screen()
        val list = rule.onNodeWithTag("timeline")
        list.performScrollToIndex(2)
        list.performTouchInput { swipeUp() }
        rule.onNodeWithText("Line 47").assertIsDisplayed()
        rule.runOnIdle { Chat.online = false }
        list.performTouchInput { swipeUp() }
        rule.runOnIdle { Chat.online = true }
        rule.onNodeWithContentDescription("Menu").performClick()
        rule.onNodeWithText("Search chat").performClick()
        list.performTouchInput { swipeUp() }
        rule.runOnIdle { assertTrue(wire.sent.none { it.optString("text") == "/new" }) }
    }

    @Test fun returnsToBottomOnSend() {
        rule.runOnUiThread { Chat.lines = List(48) { Line(it + 1L, 4, "user", "Line $it", now) } }
        screen()
        rule.onNodeWithText("Line 47").assertIsDisplayed()
        rule.onNodeWithTag("timeline").performTouchInput { swipeDown() }
        rule.onNodeWithTag("message").performTextInput("Hello")
        rule.onNodeWithContentDescription("Send").performClick()
        rule.runOnIdle { Chat.lines += Line(49, 4, "user", "Latest message", now) }
        rule.onNodeWithText("Latest message").assertIsDisplayed()
    }

    @Test fun insertionMovesHistoryUpOnceAndKeepsTypingDuringAcknowledgement() {
        rule.runOnUiThread { Chat.lines = List(25) { Line(it + 1L, 4, "user", "Line $it", now) } }
        screen()
        val editor = rule.onNodeWithTag("message")
        val previous = rule.onNodeWithText("Line 24")
        editor.performClick().performTextInput("Sent")
        rule.waitForIdle()
        rule.onNodeWithContentDescription("Send").performClick()
        rule.runOnIdle { assertEquals("", Chat.input) }
        editor.assertIsFocused().performTextInput("Next draft")
        rule.runOnIdle {
            val sent = wire.sent.single { it.getString("op") == "message" }
            Chat.ack(JSONObject().put("request", sent.getLong("request")).put("queued", true))
        }
        editor.assertIsFocused().assertTextEquals("Next draft")
        val start = previous.getUnclippedBoundsInRoot().top
        rule.mainClock.autoAdvance = false
        try {
            rule.runOnUiThread {
                Chat.lines += Line(26, 4, "user", "Sent", now)
                Chat.lines += Line(0, 4, "draft", "Checking", now, phase = "thinking")
            }
            val positions = List(10) {
                rule.mainClock.advanceTimeBy(32)
                val old = previous.getBoundsInRoot()
                val sent = rule.onNodeWithText("Sent").getBoundsInRoot()
                if (sent.bottom > sent.top) assertTrue("$old overlaps $sent", old.bottom <= sent.top)
                previous.getUnclippedBoundsInRoot().top
            }
            val end = positions.last()
            assertTrue("$start -> $positions", end < start && positions.any { it < start && it > end })
            assertTrue("$positions", positions.zipWithNext().all { (a, b) -> b <= a })
            rule.onNodeWithText("Sent").assertIsDisplayed()
            rule.onNodeWithText("Checking").assertIsDisplayed()
        } finally {
            rule.mainClock.autoAdvance = true
        }
    }

    @Test fun failedSendRestoresDraftAndIgnoresUnrelatedReceipts() {
        rule.runOnIdle {
            Chat.input = "Keep"
            Chat.send(Chat.input, true)
            val request = wire.sent.single().getLong("request")
            Chat.ack(JSONObject().put("queued", true))
            assertTrue(Chat.pending)
            Chat.ack(JSONObject().put("request", request).put("error", "Invalid"))
            assertEquals("Keep", Chat.input)
            assertFalse(Chat.pending)
            Chat.send(Chat.input, true)
            Chat.input = "Already typing"
            Chat.disconnected()
            assertEquals("Keep\nAlready typing", Chat.input)
        }
    }

    @Test fun multilineSendKeepsHistoryInPlaceUntilTheMessageArrives() {
        val text = "First line\nSecond line\nThird line\nFourth line"
        rule.runOnUiThread { Chat.lines = List(25) { Line(it + 1L, 4, "user", "Line $it", now) } }
        screen()
        val previous = rule.onNodeWithText("Line 24")
        val editor = rule.onNodeWithTag("message")
        editor.performClick().performTextInput(text)
        rule.waitForIdle()
        val start = previous.getUnclippedBoundsInRoot().top
        rule.onNodeWithContentDescription("Send").performClick()
        rule.mainClock.advanceTimeBy(500)
        editor.assertIsFocused()
        assertEquals(start, previous.getUnclippedBoundsInRoot().top)
        rule.mainClock.autoAdvance = false
        try {
            rule.runOnUiThread {
                Chat.ack(JSONObject().put("request", wire.sent.single().getLong("request")).put("queued", true))
            }
            // The server acknowledges the queue before the worker publishes the message.
            rule.mainClock.advanceTimeBy(96)
            assertEquals(start, previous.getUnclippedBoundsInRoot().top)
            rule.runOnUiThread {
                Chat.lines += Line(26, 4, "user", text, now)
                Chat.lines += Line(0, 4, "draft", "Progress", now)
            }
            val positions = List(12) {
                rule.mainClock.advanceTimeBy(32)
                previous.getUnclippedBoundsInRoot().top
            }
            assertTrue("$start -> $positions", positions.all { it <= start } && positions.last() < start)
            assertTrue("$positions", positions.zipWithNext().all { (a, b) -> b <= a + 1.dp })
        } finally {
            rule.mainClock.autoAdvance = true
        }
    }

    @Test fun inlineSuggestionsMatchPrefixesAliasesAndSkills() {
        rule.runOnUiThread {
            Chat.commands += listOf(Slash("/sessions", "", "Overview", "", false),
                Slash("/session", "<id>", "Switch", "/s", false),
                Slash("/context", "", "Tokens", "/c", false))
        }
        screen()
        val editor = rule.onNodeWithTag("message")
        editor.performClick().performTextInput("/S")
        rule.onNodeWithTag("suggestions").assertIsDisplayed()
        rule.onNodeWithText("/sessions").assertIsDisplayed()
        rule.onNodeWithText("/new").assertDoesNotExist()
        rule.onNodeWithText("/session").performClick()
        editor.assertTextEquals("/session ").performTextInput("3")
        editor.assertTextEquals("/session 3")
        rule.onNodeWithTag("suggestions").assertDoesNotExist()
        editor.performTextReplacement("Text /o")
        rule.onNodeWithTag("suggestions").assertDoesNotExist()
        editor.performTextReplacement("/oa")
        rule.onNodeWithText("/oai").performClick()
        editor.assertTextEquals("/oai ")
        editor.performTextReplacement("/c")
        rule.onNodeWithText("/context").performClick()
        rule.runOnIdle {
            assertEquals("/context", wire.sent.single { it.getString("op") == "message" }.getString("text"))
            assertEquals("", Chat.input)
        }
    }

    @Test fun telegramOnlyAttachmentsUseLocalCopiesWithoutNetworkRequests() {
        val dir = File(context.cacheDir, "attachments").apply { mkdirs() }
        val copy = File(dir, "5251").apply { writeText("Saved") }
        try {
            rule.runOnUiThread {
                Chat.lines = listOf(
                    Line(5251, 4, "file", "Local.txt", now, telegramOnly = true),
                    Line(5252, 4, "file", "Archive.zip", now, telegramOnly = true),
                    Line(5253, 4, "userfile", "Photo.png", now, 42000, telegramOnly = true)
                ).map { Line(it.snapshot()) }
            }
            screen()
            rule.onNodeWithContentDescription("Save").assertIsDisplayed()
            rule.onAllNodesWithText("Available only in Telegram").assertCountEquals(2)
            rule.onNodeWithText("Archive.zip").performClick()
            rule.onNodeWithText("Photo.png").performClick()
            rule.runOnIdle { assertTrue(wire.sent.isEmpty()) }
        } finally {
            rule.runOnUiThread { Attachments.available.remove(5251) }
            copy.delete()
        }
    }

    @Test fun uploadedPictureUsesItsReceiptAndRestoresWithoutDownload() {
        val dir = File(context.cacheDir, "attachments").apply { mkdirs() }
        val source = File(dir, "Test image.png")
        val bitmap = Bitmap.createBitmap(320, 200, Bitmap.Config.ARGB_8888)
        source.outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
        bitmap.recycle()
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.attachments", source)
        val photo = Line(5101, 4, "userfile", source.name, now, source.length(), detail = "Above the clouds")
        try {
            rule.runOnUiThread {
                Chat.input = photo.detail
                assertTrue(runBlocking { Attachments.send(context, uri) })
                val frame = wire.uploads.single()
                val split = frame.indexOf(ByteString.of(10))
                assertEquals(photo.detail, JSONObject(frame.substring(1, split).utf8()).getString("caption"))
                assertArrayEquals(source.readBytes(), frame.substring(split + 1).toByteArray())
                Chat.ack(JSONObject().put("queued", true).put("file", photo.id))
                assertArrayEquals(source.readBytes(), Attachments.available.remove(photo.id)!!.readBytes())
                Chat.lines = listOf(Line(photo.snapshot()))
            }
            screen()
            rule.waitUntil(5000) {
                rule.onAllNodesWithContentDescription("Preview: Test image.png").fetchSemanticsNodes().isNotEmpty()
            }
            rule.onNodeWithText(photo.detail).assertIsDisplayed()
            rule.onNodeWithContentDescription("Save").assertIsDisplayed()
            assertTrue(wire.sent.none { it.getString("op") == "download" })
            capture("sent-photo")
        } finally {
            source.delete()
            rule.runOnUiThread { Attachments.available.remove(photo.id)?.delete() }
            File(dir, photo.id.toString()).delete()
        }
    }

    @Test fun rejectedUploadRestoresCaptionAndRemovesPartialCopies() {
        val dir = File(context.cacheDir, "attachments").apply { mkdirs() }
        val source = File(dir, "Test.txt").apply { writeText("") }
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.attachments", source)
        try {
            rule.runOnUiThread {
                Chat.input = "My attachment"
                assertFalse(runBlocking { Attachments.send(context, uri) })
                assertFalse(Chat.pending)
                assertEquals("My attachment", Chat.input)
                assertTrue(wire.uploads.isEmpty())
                source.writeText("Example")
                assertTrue(runBlocking { Attachments.send(context, uri) })
                assertTrue(Chat.pending)
                Chat.ack(JSONObject().put("error", "File rejected"))
                assertEquals("My attachment", Chat.input)
                assertFalse(Chat.pending)
                assertTrue(runBlocking { Attachments.send(context, uri) })
                Chat.disconnected()
                assertFalse(Chat.pending)
                assertEquals("My attachment", Chat.input)
                assertFalse(dir.listFiles().orEmpty().any { it.name.startsWith("send-") })
            }
        } finally {
            source.delete()
        }
    }

    @Test fun sentPdfPreviewsItsFirstPageAndUnrenderableFilesKeepTheirCards() {
        val dir = File(context.cacheDir, "attachments").apply { mkdirs() }
        val pdf = File(dir, "5102")
        val invalid = File(dir, "5103")
        try {
            val document = PdfDocument()
            try {
                val page = document.startPage(PdfDocument.PageInfo.Builder(480, 320, 1).create())
                page.canvas.drawColor(android.graphics.Color.BLUE)
                document.finishPage(page)
                pdf.outputStream().use(document::writeTo)
            } finally {
                document.close()
            }
            invalid.writeText("Invalid PDF file")
            rule.runOnUiThread {
                Chat.lines = listOf(Line(5102, 4, "userfile", "Plan.PDF", now, pdf.length(), detail = "My plan"),
                    Line(5103, 4, "userfile", "Attachment.pdf", now, invalid.length()))
            }
            screen()
            rule.waitUntil(5000) {
                rule.onAllNodesWithContentDescription("Preview: Plan.PDF").fetchSemanticsNodes().isNotEmpty()
            }
            rule.onNodeWithText("My plan").assertIsDisplayed()
            rule.onNodeWithText("Attachment.pdf").assertIsDisplayed()
            rule.onNodeWithContentDescription("Preview: Attachment.pdf").assertDoesNotExist()
            rule.onAllNodesWithContentDescription("Save").assertCountEquals(2)
            assertTrue(wire.sent.isEmpty())
        } finally {
            rule.runOnUiThread {
                Attachments.available.remove(5102)
                Attachments.available.remove(5103)
            }
            pdf.delete()
            invalid.delete()
        }
    }

    @Test fun cancelledPhotoStaysPausedUntilExplicitDownload() {
        val photo = Line(5123, 4, "userfile", "Flight.png", now, 45000)
        rule.runOnUiThread {
            Chat.visible = false
            Chat.lines = listOf(photo)
        }
        screen()
        rule.runOnIdle {
            assertTrue(wire.sent.isEmpty())
            Chat.visible = true
        }
        rule.onNodeWithText(photo.text).performClick()
        rule.runOnIdle {
            assertEquals(listOf("download", "cancelDownload"), wire.sent.map { it.getString("op") })
            Chat.lines = emptyList()
        }
        rule.runOnIdle { Chat.lines = listOf(photo) }
        rule.onNodeWithContentDescription("Download").assertIsDisplayed()
        rule.runOnIdle { assertEquals(2, wire.sent.size) }
        rule.onNodeWithText(photo.text).performClick()
        rule.runOnIdle { assertEquals("download", wire.sent.last().getString("op")) }
        rule.onNodeWithContentDescription("Cancel").assertIsDisplayed()
    }

    @Test fun choiceIsShownWithItsQuestionAfterHistoryReload() {
        val question = Question("abc", 3, "select", "Which destination?", "", listOf("Bern", "Vienna"), false)
        rule.runOnUiThread { Chat.questions = mapOf(3 to question) }
        screen()
        rule.onNodeWithText("Vienna").performClick()
        rule.runOnIdle {
            val answer = wire.sent.single { it.getString("op") == "answer" }
            assertEquals("2", answer.getString("answer"))
            assertEquals(3, answer.getInt("session"))
            Chat.questions = emptyMap()
            val entry = Line(6, 3, "useranswer", "Vienna", now, detail = question.title)
            Chat.lines += Line(entry.snapshot())
        }
        rule.onNodeWithText("Vienna").assertIsDisplayed()
        rule.onNodeWithText(question.title).assertIsDisplayed()
        rule.onNodeWithText("Bern").assertDoesNotExist()
        rule.onNodeWithText("Enter answer").assertDoesNotExist()
    }

    @Test fun wordSearchIsLiteralAndUnderstandsUmlautsAndAccents() {
        fun matches(query: ChatQuery, text: String) = query.matches(Line(1, 3, "user", text, now))
        val query = ChatQuery("Naïve", words = true)
        assertTrue(matches(query, "Naïve, plain"))
        assertTrue(matches(query, "Non-naïve."))
        assertFalse(matches(query, "Nonnaïve"))
        assertFalse(matches(query, "Naïve2"))
        assertFalse(matches(query, "Naïve_x"))
        assertFalse(matches(query.copy(matchCase = true), "NAÏVE"))
        assertFalse(matches(ChatQuery("Cafe", words = true), "Cafe\u0301"))
        assertTrue(matches(ChatQuery("a.*[b]"), "here: a.*[b]"))
        assertFalse(matches(ChatQuery("a.*[b]"), "ab"))
        assertTrue(matches(query.copy(words = false), "Nonnaïve"))
        assertFalse(matches(ChatQuery("   "), "    "))
    }

    @Test fun searchNavigatesAndFiltersWhileNewRepliesArrive() {
        rule.runOnUiThread {
            Chat.input = "Draft"
            Chat.lines = listOf(Line(1, 3, "user", "Wait at the Gate", now - 60)) +
                List(25) { Line(it + 2L, 4, "user", "Middle line $it", now - 12) } +
                listOf(Line(27, 4, "useranswer", "No", now - 3, detail = "Is the gate open?"),
                    Line(28, 4, "userfile", "Report.txt", now - 2, 100, detail = "Gateway"),
                    Line(29, 4, "assistant", "The **Gate**!", now))
        }
        screen()
        rule.onNodeWithContentDescription("Menu").performClick()
        rule.onNodeWithText("Search chat").performClick()
        val search = rule.onNodeWithTag("search")
        search.performTextInput("Gate")
        rule.onNodeWithText("1 of 4").assertIsDisplayed()
        rule.onNodeWithText("Whole words").performClick()
        rule.onNodeWithText("1 of 3").assertIsDisplayed()
        rule.onNodeWithText("Match case").performClick()
        rule.onNodeWithText("1 of 2").assertIsDisplayed()
        rule.runOnIdle {
            val text = markdownViews().first { it.text.toString() == "The Gate!" }.text as Spanned
            assertTrue(text.getSpans(4, 8, BackgroundColorSpan::class.java).isNotEmpty())
            assertTrue(text.getSpans(4, 8, StrongEmphasisSpan::class.java).isNotEmpty())
        }
        rule.onNodeWithContentDescription("Older match").performClick()
        rule.onNodeWithText("Wait at the Gate").assertIsDisplayed()
        rule.runOnIdle { Chat.lines += Line(30, 4, "user", "Another Gate", now) }
        rule.onNodeWithText("3 of 3").assertIsDisplayed()
        rule.onNodeWithText("Wait at the Gate").assertIsDisplayed()
        rule.onNodeWithContentDescription("Newer match").performClick()
        rule.onNodeWithText("2 of 3").assertIsDisplayed()
        search.performTextReplacement("Not found")
        rule.onNodeWithText("No matches").assertIsDisplayed()
        rule.onNodeWithContentDescription("Close search").performClick()
        rule.onNodeWithTag("message").assertTextEquals("Draft")
    }

    @Test fun floatingDateUsesVisibleHistoryAndFadesAfterScrolling() {
        val older = now - 3 * 86400
        rule.runOnUiThread {
            Chat.lines = List(50) { Line(it + 1L, 4, "user", "Entry $it", if (it < 47) older else now) }
        }
        screen()
        val day = rule.onNodeWithTag("floatingDate")
        day.assertDoesNotExist()
        rule.onNodeWithTag("timeline").performTouchInput {
            swipe(center.copy(y = height * .35f), center.copy(y = height * .70f), 600)
        }
        val expected = SimpleDateFormat("MMMM d, yyyy", Locale.ENGLISH).format(Date(older * 1000))
        day.assertIsDisplayed().assertTextEquals(expected)
        rule.runOnIdle { Chat.lines += Line(51, 4, "user", "Just arrived", now) }
        rule.onNodeWithText("Just arrived").assertIsNotDisplayed()
        rule.mainClock.advanceTimeBy(1900)
        day.assertDoesNotExist()
        rule.onNodeWithContentDescription("Scroll to bottom").performClick()
        rule.onNodeWithText("Just arrived").assertIsDisplayed()
    }

    @Test fun silentSocketAllowsCatchUp() {
        rule.runOnIdle {
            ChatAlerts.lastReceived = 1000L
            try {
                assertFalse(ChatAlerts.needsCatchUp(61_000L)) // Chat is visible.
                Chat.visible = false
                assertFalse(ChatAlerts.needsCatchUp(2000L))
                assertTrue(ChatAlerts.needsCatchUp(61_000L)) // Still marked online after sleep.
                ChatAlerts.lastReceived = 61_100L
                assertFalse(ChatAlerts.needsCatchUp(61_200L)) // Live traffic resumed during fetch.
                Chat.online = false
                assertTrue(ChatAlerts.needsCatchUp(61_200L))
            } finally {
                ChatAlerts.lastReceived = 0L
            }
        }
    }

    @Test fun catchUpJobCanBeScheduledAfterConnecting() {
        val jobs = context.getSystemService(JobScheduler::class.java)
        ChatAlerts.schedule(context, false)
        try {
            ChatAlerts.schedule(context, true)
            ChatAlerts.schedule(context, true)
            val job = jobs.allPendingJobs.single { it.service.className == MessageJob::class.java.name }
            assertTrue(job.isPeriodic && job.isPersisted)
            assertNotNull(job.requiredNetwork)
        } finally {
            ChatAlerts.schedule(context, false)
        }
    }

    @Test fun typedMessageCanBeSentOnceAfterReconnecting() {
        screen()
        val editor = rule.onNodeWithTag("message")
        val send = rule.onNodeWithContentDescription("Send")
        send.assertIsNotEnabled()
        editor.performClick().performTextInput("Hello")
        send.assertIsEnabled()
        rule.runOnIdle { Chat.disconnected() }
        editor.performTextInput(" Pilot")
        editor.assertTextEquals("Hello Pilot")
        rule.onNodeWithContentDescription("Reconnect").assertIsEnabled()
        rule.runOnIdle {
            assertTrue(wire.sent.isEmpty())
            Chat.online = true
        }
        send.assertIsDisplayed().assertIsEnabled().performTouchInput { click() }
        rule.runOnIdle {
            val prompt = wire.sent.single { it.getString("op") == "message" }
            assertEquals("Hello Pilot", prompt.getString("text"))
            Chat.ack(JSONObject().put("request", prompt.getLong("request")).put("queued", true))
            assertTrue(Chat.input.isEmpty())
        }
        send.assertIsNotEnabled()
    }

    @Test fun shareAndDownload() {
        screen()
        rule.onNodeWithText("Download", substring = true).assertIsDisplayed()
        rule.onNodeWithText("Flight plan.pdf").performTouchInput { longClick() }
        rule.onNodeWithText("Share…").assertIsDisplayed()
        rule.onNodeWithText("Copy").performClick()
        rule.onNodeWithText("Flight plan.pdf").performClick()
        rule.runOnIdle {
            assertEquals("download", wire.sent.last().getString("op"))
            Attachments.chunk(context, "F5,0,4500000\n".toByteArray() + ByteArray(2250000))
        }
        rule.onNodeWithContentDescription("Cancel").assertIsDisplayed()
        rule.runOnIdle { assertEquals(2250000L, Attachments.progress[5L]) }
        rule.onNode(hasProgressBarRangeInfo(androidx.compose.ui.semantics.ProgressBarRangeInfo(.5f, 0f..1f)))
            .assertIsDisplayed()
        rule.mainClock.advanceTimeBy(300)
        capture("progress")
        rule.onNodeWithText("Flight plan.pdf").performClick()
        rule.runOnIdle {
            assertEquals("cancelDownload", wire.sent.last().getString("op"))
            assertFalse(File(context.cacheDir, "attachments/5.part").exists())
        }
    }

    @Test fun startupAlertOnlyOnce() {
        if (android.os.Build.VERSION.SDK_INT >= 33)
            instrument.uiAutomation.grantRuntimePermission(context.packageName, android.Manifest.permission.POST_NOTIFICATIONS)
        val history = listOf(Line(10, 4, "startup", "pi.lot started", now))
        rule.runOnUiThread {
            Chat.visible = false
            ChatAlerts.incoming(context, history, -1)
            ChatAlerts.incoming(context, history, 10)
            assertTrue(manager.activeNotifications.isEmpty())
            ChatAlerts.incoming(context, history, 9)
        }
        rule.waitUntil(4000) { manager.activeNotifications.size == 1 }
        val note = manager.activeNotifications.single().notification
        assertEquals("pi.lot started", note.extras.getString(Notification.EXTRA_TEXT))
        assertEquals("chat", note.channelId)
        assertEquals(0, note.flags and Notification.FLAG_ONGOING_EVENT)
    }

    @Test fun continuingChatNotification() {
        val permission = android.Manifest.permission.POST_NOTIFICATIONS
        if (android.os.Build.VERSION.SDK_INT >= 33) instrument.uiAutomation.grantRuntimePermission(context.packageName, permission)
        val first = Line(10, 4, "assistant", "One", now)
        val second = Line(11, 3, "assistant", "Two", now + 1)
        ChatAlerts.incoming(context, listOf(first), 9)
        assertTrue(manager.activeNotifications.isEmpty())
        rule.runOnUiThread { Chat.visible = false }
        ChatAlerts.incoming(context, listOf(first), 9)
        rule.waitUntil(4000) { manager.activeNotifications.size == 1 }
        val single = manager.activeNotifications.single().notification
        assertEquals(R.drawable.message, single.smallIcon.resId)
        assertNull(single.getLargeIcon())
        assertNull(NotificationCompat.MessagingStyle.extractMessagingStyleFromNotification(single))
        assertEquals("pi.lot · #4", single.extras.getString(Notification.EXTRA_TITLE))
        assertEquals("One", single.extras.getString(Notification.EXTRA_TEXT))
        ChatAlerts.incoming(context, listOf(first, second), 10)
        rule.waitUntil(4000) { manager.activeNotifications.singleOrNull()?.notification?.number == 2 }
        val note = manager.activeNotifications.single().notification
        assertEquals("pi.lot · #3", note.extras.getString(Notification.EXTRA_TITLE))
        assertEquals("Two", note.extras.getString(Notification.EXTRA_TEXT))
        assertEquals("Two\n\npi.lot · #4\nOne", note.extras.getString(Notification.EXTRA_BIG_TEXT))
        rule.runOnUiThread { Chat.visible = true; ChatAlerts.read(context) }
        rule.waitUntil(4000) { manager.activeNotifications.isEmpty() }
    }

    @Test fun toggleFiltersLiveAndMissedReplies() {
        if (android.os.Build.VERSION.SDK_INT >= 33)
            instrument.uiAutomation.grantRuntimePermission(context.packageName, android.Manifest.permission.POST_NOTIFICATIONS)
        val old = Line(10, 4, "assistant", "Telegram", now)
        val fresh = Line(12, 4, "assistant", "App", now + 1)
        rule.runOnUiThread {
            Chat.visible = false
            ChatAlerts.delivery(context, JSONObject().put("appAlertsAfter", -1))
            ChatAlerts.incoming(context, listOf(old), 9)
            ChatAlerts.post(context, listOf(Line(0, 4, "question", "Question", now)))
            assertTrue(manager.activeNotifications.isEmpty())
            ChatAlerts.delivery(context, JSONObject().put("appAlertsAfter", 11))
            ChatAlerts.incoming(context, listOf(old, fresh), 9)
        }
        rule.waitUntil(4000) {
            val note = manager.activeNotifications.singleOrNull()?.notification ?: return@waitUntil false
            note.extras.getString(Notification.EXTRA_BIG_TEXT) == "App"
        }
        rule.runOnUiThread { ChatAlerts.delivery(context, JSONObject().put("appAlertsAfter", -1)) }
        rule.waitUntil(4000) { manager.activeNotifications.isEmpty() }
        rule.runOnUiThread {
            ChatAlerts.delivery(context, JSONObject())
            assertEquals(0L, Chat.appAlertsAfter)
        }
    }

    private fun markdownViews() = (rule.activity.window.decorView as ViewGroup)
        .descendants.filterIsInstance<TextView>().filter { it.text is Spanned }.toList()

    private fun rows(view: TextView): List<TableRowSpan> {
        val text = view.text as Spanned
        return text.getSpans(0, text.length, TableRowSpan::class.java).sortedBy { text.getSpanStart(it) }
    }

    @Test fun standaloneTableAfterStreamingHasVisibleAlignedCellsAndCopiesMarkdown() {
        val table = """
            | Airfield | Approach | Departure |
            |:----------|-------:|-------:|
            | Test East | 120 m | 4 km |
            | Hilltown West | 250 m | 2 km |
            | North Harbor | 330 m | 3 km |
            | Central Field | 440 m | 5 km |
            | **Total** | **1,140 m** | **14 km** |
        """.trimIndent()
        val draft = Line(0, 4, "draft", table.take(100), now, phase = "writing")
        rule.runOnUiThread { Chat.lines = listOf(draft) }
        screen()
        rule.runOnIdle { Chat.lines = listOf(draft.copy(id = 9, role = "assistant", text = table)) }
        rule.waitUntil(5000) {
            rule.runOnUiThread { markdownViews().any { rows(it).size == 6 && rows(it).last().cellWidth() > 0 } }
        }
        capture("table")
        rule.runOnIdle {
            val view = markdownViews().single { rows(it).size == 6 }
            val cells = rows(view)
            assertTrue(view.width > 200 * context.resources.displayMetrics.density)
            val last = cells.last()
            assertEquals("Total", last.findLayoutForHorizontalOffset(1)!!.text.toString())
            val value = last.findLayoutForHorizontalOffset(last.cellWidth() + 1)!!
            assertEquals("1,140 m", value.text.toString())
            assertEquals(Layout.Alignment.ALIGN_OPPOSITE, value.alignment)
            assertTrue(view.performLongClick())
        }
        rule.onNodeWithText("Share…").assertIsDisplayed()
        rule.onNodeWithText("Copy").performClick()
        val clipboard = context.getSystemService(ClipboardManager::class.java)
        assertEquals(table, clipboard.primaryClip!!.getItemAt(0).text.toString())
    }

    @Test fun wideTableScrollsIndependentlyOfProseAndFencedCode() {
        val table = "A | B | C | D | E | F\n---|---|---|---|---|---:\nTest \\| East | <b>2</b> | A<br>B | 4 | 5 | 6"
        val renderer = markdownRenderer(context)
        rule.setContent {
            Box(Modifier.width(280.dp)) {
                MarkdownText("**Plan**\n\n$table\n\n<i>End</i>\n\n```md\n$table\n```", renderer, Color.Black, 16.sp, false)
            }
        }
        rule.waitUntil(5000) {
            rule.runOnUiThread { markdownViews().any { rows(it).lastOrNull()?.let { row -> row.cellWidth() > 0 } == true } }
        }
        fun x(view: TextView) = IntArray(2).also { view.getLocationOnScreen(it) }[0]
        val (grid, prose) = rule.runOnIdle {
            val views = markdownViews()
            val grid = views.single { rows(it).isNotEmpty() }
            assertTrue(grid.width > 280 * context.resources.displayMetrics.density)
            val row = rows(grid).last()
            fun cell(i: Int) = row.findLayoutForHorizontalOffset(i * row.cellWidth() + 1)!!.text as Spanned
            assertEquals("Test | East", cell(0).toString())
            assertEquals("2", cell(1).toString())
            assertEquals(1, cell(1).getSpans(0, 1, StrongEmphasisSpan::class.java).size)
            assertEquals("A\nB", cell(2).toString())
            assertTrue(views.any { it.text.startsWith("End") && it.text.contains("A | B | C") })
            grid to views.single { it.text.toString() == "Plan" }
        }
        val before = rule.runOnIdle { x(grid) to x(prose) }
        rule.onNode(hasScrollAction()).performTouchInput { swipeLeft() }
        rule.runOnIdle {
            assertTrue(x(grid) < before.first)
            assertEquals(before.second, x(prose))
        }
    }

    @Test fun searchRevealsAndMarksCellsInWideTables() {
        val table = "A | B | C | D | E | F\n---|---|---|---|---|---:\nBern | 2 | 3 | 4 | 5 | **Transfer**"
        rule.runOnUiThread { Chat.lines = listOf(Line(1, 4, "assistant", table, now)) }
        screen()
        rule.onNodeWithContentDescription("Menu").performClick()
        rule.onNodeWithText("Search chat").performClick()
        val search = rule.onNodeWithTag("search")
        search.performTextInput("transfer")
        rule.onNodeWithText("1 of 1").assertIsDisplayed()
        fun checkCell(column: Int, label: String) {
            rule.waitUntil(5000) {
                rule.runOnUiThread {
                    val view = markdownViews().firstOrNull { rows(it).size == 2 } ?: return@runOnUiThread false
                    val row = rows(view).last()
                    val w = row.cellWidth()
                    if (w <= 0) return@runOnUiThread false
                    val text = row.findLayoutForHorizontalOffset(column * w + 1)?.text as? Spanned
                        ?: return@runOnUiThread false
                    val x = IntArray(2).also { view.getLocationOnScreen(it) }[0] + column * w
                    text.toString() == label && text.getSpans(0, text.length, BackgroundColorSpan::class.java).isNotEmpty()
                        && x >= 0 && x + w <= rule.activity.window.decorView.width
                }
            }
        }
        checkCell(5, "Transfer")
        rule.onNodeWithText("Match case").performClick()
        rule.onNodeWithText("No matches").assertIsDisplayed()
        search.performTextReplacement("Bern")
        checkCell(0, "Bern")
    }

    @Test fun searchShowsMatchingLineInTallRepliesAndTables() {
        val text = (1..80).joinToString("\n\n") { if (it == 6) "**Destination**" else "Line $it" }
        val table = "Flight | Gate\n---|---\n" + (1..50).joinToString("\n") {
            when (it) {
                7 -> "Geneva | **Arrival**"
                44 -> "Davos | **Departure**"
                else -> "Bern with a stopover | $it"
            }
        }
        rule.runOnUiThread {
            Chat.lines = listOf(Line(1, 4, "assistant", text, now), Line(2, 4, "assistant", table, now)) +
                List(22) { Line(it + 3L, 4, "user", "More messages $it", now) }
        }
        screen()
        rule.onNodeWithContentDescription("Menu").performClick()
        rule.onNodeWithText("Search chat").performClick()
        val search = rule.onNodeWithTag("search")
        fun checkMatch(query: String, line: (TextView) -> Int?) {
            search.performTextReplacement(query)
            rule.onNodeWithText("1 of 1").assertIsDisplayed()
            rule.waitForIdle()
            capture("tall-$query")
            rule.runOnIdle {
                val views = markdownViews()
                val y = views.firstNotNullOfOrNull { view ->
                    line(view)?.let {
                        val top = IntArray(2).also { pos -> view.getLocationOnScreen(pos) }[1]
                        top + (view.layout.getLineTop(it) + view.layout.getLineBottom(it)) / 2
                    }
                } ?: error("Missing $query, visible blocks: ${views.map { it.text.take(20) to rows(it).size }}")
                val height = rule.activity.window.decorView.height
                assertTrue("$query at $y of $height", y in (height / 5)..(height * 4 / 5))
            }
        }
        checkMatch("Destination") { view ->
            view.text.indexOf("Destination").takeIf { it >= 0 }?.let { view.layout.getLineForOffset(it) }
        }
        checkMatch("Arrival") { view -> if (rows(view).size == 51) 7 else null }
        checkMatch("Departure") { view -> if (rows(view).size == 51) 44 else null }
    }

    @Test fun sandboxRendersLocalHtml() {
        lateinit var page: android.webkit.WebView
        rule.runOnUiThread {
            val html = """<style>body{background:#ff8100}</style>
                <script>
                  try { top.document.body; } catch(e) { document.body.style.background='#14cc77'; }
                </script>"""
            page = sandbox(context, "<body>$html</body>")
            rule.activity.setContentView(page)
            assertFalse(page.settings.allowFileAccess)
            assertFalse(page.settings.allowContentAccess)
            assertFalse(page.settings.domStorageEnabled)
            assertTrue(page.settings.blockNetworkLoads)
        }
        rule.waitUntil(8000) {
            val capture = instrument.uiAutomation.takeScreenshot()
            val rgb = capture.getPixel(capture.width / 2, capture.height / 2)
            capture.recycle()
            rgb == 0xff14cc77.toInt()
        }
        rule.runOnUiThread {
            rule.activity.setContentView(android.view.View(context))
            page.destroy()
        }
    }

    @Test fun windowsFollowSession() {
        screen()
        val row = JSONObject().put("id", "a").put("format", "html").put("title", "Altimeter")
            .put("content", "<button onclick='this.innerText=123'>Test</button>")
        val packet = JSONObject().put("viewSession", 4).put("views", JSONArray().put(row))
        rule.runOnIdle { Panels.update(packet) }
        rule.onNodeWithText("Altimeter").assertIsDisplayed()
        fun page(container: android.view.View): android.webkit.WebView? {
            if (container is android.webkit.WebView) return container
            if (container is android.view.ViewGroup) for (i in 0 until container.childCount) {
                page(container.getChildAt(i))?.let { return it }
            }
            return null
        }
        val first = rule.runOnIdle { requireNotNull(page(rule.activity.window.decorView)) }
        rule.onNodeWithText("Altimeter").performTouchInput { swipeUp() }
        rule.runOnIdle { Chat.select(3); Panels.update(packet) }
        rule.onNodeWithText("Altimeter").assertDoesNotExist()
        rule.runOnIdle { assertNull(page(rule.activity.window.decorView)) }
        rule.runOnIdle { Chat.select(4); Panels.update(packet) }
        rule.runOnIdle { assertSame(first, page(rule.activity.window.decorView)) }
        rule.onNodeWithContentDescription("Minimize").performClick()
        rule.onNodeWithText("Views", substring = true).performClick()
        rule.runOnIdle { assertSame(first, page(rule.activity.window.decorView)) }
        rule.onNodeWithContentDescription("Close view").performClick()
        rule.runOnIdle { assertEquals("closeView", wire.sent.last().getString("op")) }
    }

    @Test fun requestAndBrowserControlsFollowTheSession() {
        screen()
        val row = JSONObject().put("id", "browser1").put("origin", "https://example.test")
            .put("name", "Flight plan").put("login", false).put("verification", true)
            .put("mine", false).put("busy", false)
        rule.runOnIdle { Live.update(JSONArray().put(row)) }
        rule.onNodeWithText("Open").performClick()
        rule.runOnIdle {
            assertTrue(Live.expanded)
            assertEquals("take", wire.sent.last().getString("op"))
            Chat.select(3)
            assertTrue(Live.windows.isEmpty())
            assertFalse(Live.expanded)
            assertNull(Live.frame)
            Chat.select(4)
            Live.update(JSONArray().put(row))
        }
        rule.onNodeWithContentDescription("Close tab").performClick()
        rule.onNode(isToggleable()).performClick()
        rule.onNodeWithText("Close").performClick()
        rule.runOnIdle { assertEquals("close-session", wire.sent.last().getString("op")) }
    }

    @Test fun rememberLoginRequiresExplicitChoice() {
        screen()
        val w = WindowInfo("browser1", "Demo", "https://example.test", true, false, false, false, emptyList(),
            autoLogin = true)
        rule.runOnIdle { Live.windows = listOf(w) }
        rule.onNodeWithText("I need your sign-in details", substring = true).assertIsDisplayed()
        rule.onNodeWithText("Open").performClick()
        rule.onNodeWithText("only saved account", substring = true).assertExists()
        rule.onNode(isToggleable()).assertIsOff()
        rule.onNodeWithText("Save in pi.lot vault").performClick()
        rule.onNode(isToggleable()).assertIsOn()
        rule.onNodeWithText("Email or username").performTextInput("test@example.test")
        rule.onNodeWithText("Password").performTextInput("test-only")
        rule.onNodeWithContentDescription("Show password").performClick()
        rule.onNodeWithText("test-only").assertExists()
        rule.onNodeWithContentDescription("Hide password").performClick()
        rule.onNodeWithText("Sign in").performClick()
        rule.runOnIdle {
            val sent = wire.sent.last()
            assertEquals("login", sent.getString("op"))
            assertEquals(w.id, sent.getString("id"))
            assertEquals(w.origin, sent.getString("origin"))
            assertTrue(sent.getBoolean("remember"))
            assertTrue(Chat.lines.none { "test-only" in it.text })
            assertTrue(Chat.input.isEmpty())
        }
    }

    @Test fun savedLoginShowsProgressAndAllowsManualTakeover() {
        screen()
        val row = JSONObject().put("id", "browser1").put("origin", "https://example.test")
            .put("name", "Demo").put("login", true).put("mine", true).put("busy", true)
            .put("autoLogin", true).put("loginRunning", true).put("loginStatus", "Signing in…")
        rule.runOnIdle { Live.update(JSONArray().put(row)) }
        rule.onNodeWithText("Signing in…").assertIsDisplayed()
        rule.onNodeWithText("Open").assertDoesNotExist()
        rule.onNodeWithContentDescription("Resize").performClick()
        rule.onNodeWithText("Return control to pi.lot").assertDoesNotExist()
        rule.runOnIdle {
            val done = JSONObject(row.toString()).put("login", false).put("busy", false).put("mine", false)
                .put("loginRunning", false).put("loginStatus", "")
            Live.update(JSONArray().put(done))
            assertFalse(Live.expanded)
            assertTrue(wire.sent.none { it.getString("op") == "release" || it.getString("op") == "login" })
            Live.update(JSONArray().put(row))
        }
        rule.onNodeWithContentDescription("Resize").performClick()
        rule.onNodeWithText("Take control").performClick()
        rule.runOnIdle {
            assertEquals("take", wire.sent.last().getString("op"))
            Live.update(JSONArray().put(row.put("loginRunning", false).put("loginStatus", "Please verify your identity.")))
        }
        rule.onNodeWithText("Please verify your identity.").assertIsDisplayed()
        rule.onNodeWithText("Return control to pi.lot").assertIsDisplayed()
    }
}
