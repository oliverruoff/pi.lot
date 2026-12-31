package dev.pilot.chat

import android.app.*
import android.content.Intent
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import androidx.compose.runtime.*
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.TextFieldValue
import androidx.core.content.edit
import okhttp3.*
import okio.ByteString
import okio.ByteString.Companion.encodeUtf8
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.TimeUnit

data class Line(val id: Long, val session: Int, val role: String, val text: String, val ts: Long,
    val size: Long = 0, val phase: String = "", val detail: String = "", val queueId: String = "",
    val telegramOnly: Boolean = false,
    val bubble: String = when {
        queueId.isNotEmpty() -> "q$queueId"
        id > 0 -> "m$id"
        else -> "d$session-${System.nanoTime()}"
    }) {
    constructor(obj: JSONObject) : this(obj.optLong("id"), obj.getInt("session"),
        obj.getString("role"), obj.getString("text"), obj.getLong("ts"), obj.optLong("size"),
        obj.optString("phase"), obj.optString("detail"), obj.opt("queueId") as? String ?: "",
        obj.optBoolean("telegramOnly"))

    val waiting get() = id == 0L && queueId.isNotEmpty()

    fun snapshot(): JSONObject = JSONObject().put("id", id).put("session", session).put("role", role)
        .put("text", text.take(4096)).put("ts", ts).put("size", size).put("detail", detail.take(4096))
        .apply { if (telegramOnly) put("telegramOnly", true) }
}

data class Slash(val name: String, val usage: String, val description: String, val alias: String, val skill: Boolean)
data class Question(val id: String, val session: Int, val method: String, val title: String, val message: String,
                    val options: List<String>, val secure: Boolean) {
    constructor(obj: JSONObject) : this(obj.getString("id"), obj.getInt("session"), obj.getString("method"),
        obj.getString("title"), obj.optString("message"), obj.getJSONArray("options").let { a ->
            List(a.length()) { a.getString(it) }
        }, obj.optBoolean("secure"))
}

object Chat {
    const val CONNECTING = "Connecting…"
    var lines by mutableStateOf(listOf<Line>())
    // Only the timeline includes waiting prompts. The cache and alerts use confirmed messages.
    private var queued by mutableStateOf(mapOf<String, Line>())
    val timeline get() = if (queued.isEmpty()) lines else lines + queued.values
    var status by mutableStateOf("")
    var paired by mutableStateOf(false)
    var online by mutableStateOf(false)
    var visible by mutableStateOf(false)
    @Volatile var socket: WebSocket? = null
    private var submitted by mutableStateOf<TextFieldValue?>(null)
    val pending get() = submitted != null
    var editor by mutableStateOf(TextFieldValue())
    var input: String
        get() = editor.text
        set(value) { editor = TextFieldValue(value, TextRange(value.length)) }
    var sessions by mutableStateOf(mapOf<Int, String>())
    var active by mutableIntStateOf(0)
    var appAlertsAfter by mutableLongStateOf(0L)
    var androidOnly by mutableStateOf(false)
    var commands by mutableStateOf(listOf<Slash>())
    private val telegramCommands = setOf("/toggle", "/adduser", "/users", "/removeuser")
    val availableCommands by derivedStateOf {
        if (androidOnly) commands.filterNot { it.name in telegramCommands } else commands
    }
    var questions by mutableStateOf(mapOf<Int, Question>())
    var cronjobs by mutableStateOf<JSONObject?>(null)
    var google by mutableStateOf<JSONObject?>(null)
    var notice by mutableStateOf("")
    var scrollEpoch by mutableIntStateOf(0)
    private var sequence = 0L
    private var inputRequest: Long? = null

    fun transmit(obj: JSONObject): Boolean = online && socket?.send(obj.toString().encodeUtf8()) == true

    fun send(text: String, fromInput: Boolean = false) {
        if (fromInput && pending) return
        val request = ++sequence
        if (!transmit(JSONObject().put("op", "message").put("request", request).put("text", text.trim()))) return
        if (fromInput) beginInput(request)
        scrollEpoch++
    }

    // Keep the text field (and its IME connection) editable while the server acknowledges the send.
    fun beginInput(request: Long? = null) {
        submitted = editor
        inputRequest = request
        input = ""
    }

    fun finishInput(success: Boolean) {
        val old = submitted ?: return
        if (!success && old.text.isNotEmpty()) {
            if (input.isEmpty()) editor = old else input = "${old.text}\n$input"
        }
        submitted = null
        inputRequest = null
    }

    fun ack(obj: JSONObject) {
        val request = if (obj.has("request")) obj.optLong("request") else null
        if (pending && request == inputRequest) {
            val ok = obj.optBoolean("queued")
            if (request == null) Attachments.uploaded(if (ok) obj.optLong("file") else 0)
            finishInput(ok)
        }
        if (obj.has("error")) notice = obj.getString("error")
    }

    fun updateQueue(data: JSONObject): Boolean {
        val prompt = data.optJSONObject("queuedPrompt")
        val cancelled = data.optJSONArray("cancelled")
        if (prompt != null) {
            val line = Line(prompt)
            if (line.waiting && lines.none { it.queueId == line.queueId }) queued += line.queueId to line
        }
        if (cancelled != null) queued -= List(cancelled.length()) { cancelled.getString(it) }
        return prompt != null || cancelled != null || queued.isNotEmpty()
    }

    private fun JSONObject.rows(name: String): List<Line> {
        val values = optJSONArray(name) ?: return emptyList()
        return List(values.length()) { Line(values.getJSONObject(it)) }
    }

    fun restoreQueue(data: JSONObject) {
        queued = data.rows("queuedPrompts").filter { it.waiting }.associateBy { it.queueId }
    }

    fun restoreHistory(data: JSONObject): List<Line> {
        val history = data.rows("history")
        lines = history + data.rows("drafts")
        restoreQueue(data)
        return history
    }

    fun append(line: Line) {
        if (line.queueId.isNotEmpty()) {
            queued -= line.queueId
            if (lines.any { it.queueId == line.queueId }) return
        }
        val old = if (line.role !in listOf("assistant", "draft")) -1
            else lines.indexOfFirst { it.role == "draft" && it.session == line.session }
        lines = if (old < 0) (lines + line).takeLast(200)
            else lines.toMutableList().apply { set(old, line.copy(bubble = get(old).bubble)) }
    }

    fun select(session: Int) {
        if (active == session) return
        Live.clear()
        Panels.clear()
        active = session
        Live.watch()
    }

    fun disconnected() {
        online = false
        finishInput(false)
        queued = emptyMap()
        lines = lines.filterNot { it.role == "draft" }
        questions = emptyMap()
        cronjobs = null
        google = null
        notice = ""
        Live.clear()
        Vault.clear()
        Panels.clear()
        Attachments.disconnected()
    }
}

class ChatService : Service() {
    private val main = Handler(Looper.getMainLooper())
    private val http = OkHttpClient.Builder().pingInterval(30, TimeUnit.SECONDS)
        .followRedirects(false).build()
    private val notifications by lazy { getSystemService(NotificationManager::class.java) }
    private val prefs by lazy { pairing() }
    private var delay = 1L
    private var code = ""
    private var address = ""

    override fun onBind(intent: Intent?) = null

    override fun onCreate() {
        super.onCreate()
        ChatAlerts.channels(this)
        address = prefs.getString("url", "")!!
        Chat.paired = address.isNotEmpty()
        if (Chat.paired) {
            val saved = JSONArray(prefs.getString("recent", "[]"))
            Chat.lines = List(saved.length()) { Line(saved.getJSONObject(it)) }
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == "forget") {
            forget("Signed out")
            return START_NOT_STICKY
        }
        val background = Chat.paired && (intent?.action == "background" ||
            (intent == null && !Chat.visible && getSharedPreferences("appearance", 0).getBoolean("instant", false)))
        val foreground = if (background) {
            runCatching {
                startForeground(1, ChatAlerts.builder(this, "connection")
                    .setContentTitle("pi.lot").setContentText("Instant background delivery")
                    .setOngoing(true).setSilent(true).build())
            }.isSuccess
        } else {
            stopForeground(STOP_FOREGROUND_REMOVE)
            false
        }
        if (intent?.hasExtra("code") == true) {
            address = intent.getStringExtra("url")!!
            code = intent.getStringExtra("code")!!
        }
        if (address.isEmpty()) {
            stopSelf(startId)
            return START_NOT_STICKY
        }
        if (Chat.socket == null || intent?.hasExtra("code") == true) connect()
        return if (foreground) START_STICKY else START_NOT_STICKY
    }

    private fun forget(reason: String) {
        Attachments.clear(this)
        ChatAlerts.schedule(this, false)
        prefs.edit { clear() }
        Chat.paired = false
        Chat.lines = emptyList()
        Chat.finishInput(true)
        Chat.input = ""
        Chat.sessions = emptyMap()
        Chat.commands = emptyList()
        Chat.androidOnly = false
        Chat.active = 0
        Chat.status = reason
        notifications.cancelAll()
        stopSelf()
    }

    override fun onDestroy() {
        main.removeCallbacksAndMessages(null)
        Chat.socket?.cancel()
        Chat.socket = null
        Chat.disconnected()
        super.onDestroy()
    }

    private fun connect() {
        main.removeCallbacksAndMessages(null)
        Chat.socket?.cancel()
        Chat.status = Chat.CONNECTING
        val auth = code.ifEmpty { prefs.getString("token", "")!! }
        Chat.socket = http.newWebSocket(Request.Builder().url(address).build(), object : WebSocketListener() {
            override fun onOpen(ws: WebSocket, response: Response) { ws.send(auth) }
            override fun onMessage(ws: WebSocket, bytes: ByteString) {
                if (bytes.size > 0 && bytes[0] == 70.toByte()) {
                    if (Chat.socket === ws) Attachments.chunk(this@ChatService, bytes.toByteArray())
                    return
                }
                val frame = Live.decode(bytes.toByteArray()) ?: return
                main.post { if (Chat.socket === ws && Live.selected == frame.id && !Live.hidden && Chat.visible) Live.frame = frame }
            }
            override fun onMessage(ws: WebSocket, text: String) {
                main.post {
                    if (Chat.socket === ws) runCatching { receive(JSONObject(text)) }
                        .onFailure {
                            disconnected(ws, false, "Couldn’t read the server response (${it.javaClass.simpleName}).")
                            ws.cancel()
                        }
                }
            }
            override fun onClosing(ws: WebSocket, code: Int, reason: String) {
                ws.close(1000, null)
                disconnected(ws, code == 4001, "The server closed the connection (WebSocket $code).")
            }
            override fun onFailure(ws: WebSocket, t: Throwable, response: Response?) {
                val url = ws.request().url
                val reason = when {
                    response != null -> "HTTP ${response.code} · No WebSocket connection. Check the server URL and port."
                    t is java.net.UnknownHostException -> "DNS lookup failed. Check the server name, Tailscale and MagicDNS."
                    t is javax.net.ssl.SSLException -> "TLS connection failed. Check the server certificate."
                    t is java.net.SocketTimeoutException -> "Connection timed out. Check whether pi.lot can use your VPN."
                    else -> "Connection failed (${t.javaClass.simpleName})."
                }
                disconnected(ws, false, "${url.host}:${url.port} · $reason")
            }
        })
    }

    private fun disconnected(ws: WebSocket, revoked: Boolean, reason: String) {
        main.post {
            if (Chat.socket !== ws) return@post
            Chat.socket = null
            Chat.disconnected()
            when {
                revoked -> forget(if (Chat.paired) "Device removed. Pair again with a new code."
                    else "Invalid or expired code. Get a new code and try again.")
                !Chat.paired -> forget(reason)
                else -> {
                    Chat.status = "Offline · retrying in ${delay}s"
                    main.postDelayed({ connect() }, delay * 1000)
                    delay = (delay * 2).coerceAtMost(60)
                }
            }
        }
    }

    private fun receive(data: JSONObject) {
        ChatAlerts.lastReceived = SystemClock.elapsedRealtime()
        when {
            data.has("waiting") -> {
                // Older servers only send a count.
                if (!Chat.updateQueue(data) && Chat.visible) android.widget.Toast.makeText(this,
                    "#${data.getInt("session")} · ${data.getInt("waiting")} queued", android.widget.Toast.LENGTH_SHORT).show()
                return
            }
            data.has("cronjobs") -> { Chat.cronjobs = data; return }
            data.has("google") || data.has("googleError") -> { Chat.google = data; return }
            data.has("cursor") -> return Live.cursor(data)
            data.has("fileEvent") -> return Attachments.event(this, data)
            data.has("vaultEntries") || data.has("vaultSecret") -> return Vault.receive(data)
            data.has("views") -> {
                if (data.has("queuedPrompts")) Chat.restoreQueue(data)
                return Panels.update(data)
            }
            data.has("notification") -> {
                Chat.notice = data.getString("notification")
                return
            }
            data.has("question") -> {
                val n = data.getInt("session")
                val q = data.optJSONObject("question")?.let(::Question)
                Chat.questions = if (q != null) Chat.questions + (n to q) else Chat.questions - n
                Chat.lines = Chat.lines.filterNot { it.session == n && it.role == "draft" }
                if (q != null) ChatAlerts.post(this, listOf(Line(0, n, "question", q.title, System.currentTimeMillis() / 1000)))
                return
            }
        }
        data.optJSONArray("commands")?.let { values ->
            Chat.commands = List(values.length()) {
                val row = values.getJSONObject(it)
                Slash(row.getString("name"), row.optString("usage"), row.optString("description"),
                    row.optString("alias"), row.optBoolean("skill"))
            }
            if (!data.has("history")) return
        }
        if (data.has("windows")) {
            if (data.optInt("windowSession", Chat.active) == Chat.active) {
                val old = Live.windows.filter { it.requested }.map { it.id }
                Live.update(data.getJSONArray("windows"))
                val requests = Live.windows.filter { it.requested && it.id !in old }
                if (requests.isNotEmpty()) ChatAlerts.post(this, requests.map {
                    Line(0, Chat.active, "request", it.requestText,
                        System.currentTimeMillis() / 1000)
                })
            }
            return
        }
        if (data.has("browserError")) {
            android.widget.Toast.makeText(this, data.getString("browserError"), android.widget.Toast.LENGTH_LONG).show()
            return
        }
        if (data.has("sessions")) {
            ChatAlerts.delivery(this, data)
            val sessions = data.getJSONObject("sessions")
            Chat.sessions = sessions.keys().asSequence().associate { it.toInt() to sessions.getString(it) }.toSortedMap(reverseOrder())
            Chat.select(data.getInt("active"))
            if (!data.has("history")) return
        }
        val last = prefs.getLong("last", -1)
        val incoming: List<Line>
        when {
            data.has("history") -> {
                incoming = Chat.restoreHistory(data)
                if (data.has("token")) {
                    prefs.edit { putString("url", address); putString("token", data.getString("token")) }
                    code = ""
                }
                val questions = data.optJSONArray("questions") ?: JSONArray()
                Chat.questions = List(questions.length()) { Question(questions.getJSONObject(it)) }.associateBy { it.session }
                Chat.paired = true
                Chat.online = true
                Chat.transmit(JSONObject().put("op", "hello"))
                Live.watch()
                ChatAlerts.schedule(this, true)
                delay = 1
                Chat.status = "Connected"
            }
            data.has("queued") || data.has("error") -> {
                Chat.ack(data)
                return
            }
            else -> {
                val line = Line(data)
                if (line.role == "user") {
                    Chat.select(data.optInt("active", Chat.active))
                    val title = data.optString("title").ifBlank { Chat.sessions[line.session] ?: line.text.take(25) }
                    Chat.sessions = Chat.sessions + (line.session to title)
                }
                incoming = listOf(line)
                Chat.append(line)
            }
        }
        ChatAlerts.incoming(this, incoming, last)
        if (incoming.lastOrNull()?.role != "draft") {
            val recent = JSONArray()
            Chat.lines.takeLast(50).filter { it.role != "draft" }.forEach { recent.put(it.snapshot()) }
            prefs.edit {
                putLong("last", if (data.has("history")) incoming.lastOrNull()?.id ?: 0 else maxOf(last, incoming.last().id))
                putString("recent", recent.toString())
            }
        }
    }
}
