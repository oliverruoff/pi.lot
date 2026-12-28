package dev.pilot.chat

import android.app.*
import android.app.job.*
import android.content.*
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Log
import android.widget.Toast
import androidx.core.app.NotificationCompat
import androidx.core.content.edit
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import okhttp3.*
import org.json.JSONObject
import java.util.concurrent.TimeUnit

@Suppress("DEPRECATION")
internal fun Context.pairing(): SharedPreferences {
    val key = MasterKey.Builder(this).setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build()
    return EncryptedSharedPreferences.create(this, "pairing", key,
        EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
        EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM)
}

object ChatAlerts {
    private const val CHAT_ID = 20
    private const val JOB_ID = 2211

    fun channels(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel("connection", "Hintergrunddienst", NotificationManager.IMPORTANCE_LOW))
        nm.createNotificationChannel(NotificationChannel("chat", "Nachrichten", NotificationManager.IMPORTANCE_HIGH))
    }

    fun schedule(context: Context, enabled: Boolean) {
        // A rejected background job must never tear down the live chat.
        try {
            val jobs = context.getSystemService(JobScheduler::class.java)
            if (!enabled) jobs.cancel(JOB_ID)
            else if (jobs.getPendingJob(JOB_ID) == null) {
                jobs.schedule(JobInfo.Builder(JOB_ID, ComponentName(context, MessageJob::class.java))
                    .setPeriodic(TimeUnit.MINUTES.toMillis(15)).setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                    .setPersisted(true).build())
            }
        } catch (e: RuntimeException) {
            Log.w("ChatAlerts", "Could not update background message job", e)
        }
    }

    fun read(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java)
        nm.cancel(CHAT_ID)
        nm.activeNotifications.filter { it.tag == "session" }.forEach { nm.cancel(it.tag, it.id) }
    }

    fun builder(context: Context, channel: String): NotificationCompat.Builder {
        val open = PendingIntent.getActivity(context, 0,
            Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP), PendingIntent.FLAG_IMMUTABLE)
        return NotificationCompat.Builder(context, channel).setSmallIcon(R.drawable.message)
            .setContentIntent(open).setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setColor(0xffbf5c24.toInt())
    }

    // A suspended socket may still look online until its next ping times out.
    var lastReceived = 0L

    fun needsCatchUp(now: Long = SystemClock.elapsedRealtime()) =
        !Chat.visible && (!Chat.online || lastReceived == 0L || now - lastReceived >= 60_000)

    fun delivery(context: Context, data: JSONObject) {
        Chat.androidOnly = data.optBoolean("androidOnly")
        // Older servers omit the field and deliver all new replies to the app.
        Chat.appAlertsAfter = data.optLong("appAlertsAfter", 0L)
        if (Chat.appAlertsAfter < 0) read(context)
    }

    fun incoming(context: Context, lines: List<Line>, last: Long) {
        if (last < 0 || Chat.appAlertsAfter < 0) return
        val cursor = maxOf(last, Chat.appAlertsAfter)
        if (Chat.visible) {
            lines.lastOrNull { it.id > cursor && it.role == "startup" }?.let {
                Toast.makeText(context, it.text, Toast.LENGTH_SHORT).show()
            }
            return
        }
        val fresh = lines.filter { it.id > cursor && it.role in listOf("assistant", "file", "panel", "startup") }
        if (fresh.isNotEmpty()) post(context, fresh)
    }

    fun post(context: Context, lines: List<Line>) {
        val nm = context.getSystemService(NotificationManager::class.java)
        if (Chat.visible || Chat.appAlertsAfter < 0 || !nm.areNotificationsEnabled()) return
        val latest = lines.lastOrNull() ?: return
        val previous = nm.activeNotifications.firstOrNull { it.id == CHAT_ID }?.notification
        // Use the standard app icon slot. One UI reserves it for an avatar in MessagingStyle.
        fun title(line: Line) = "pi.lot · #${line.session}"
        val text = latest.text.take(1200)
        val expanded = buildString {
            append(text)
            for (line in lines.takeLast(20).dropLast(1).asReversed()) {
                append("\n\n${title(line)}\n${line.text.take(1200)}")
            }
            previous?.extras?.let { extras ->
                val earlier = extras.getCharSequence(Notification.EXTRA_BIG_TEXT) ?: return@let
                append("\n\n${extras.getCharSequence(Notification.EXTRA_TITLE)}\n$earlier")
            }
        }.take(5000)
        val note = builder(context, "chat").setContentTitle(title(latest)).setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(expanded)).setAutoCancel(true)
            .setCategory(NotificationCompat.CATEGORY_MESSAGE).setNumber((previous?.number ?: 0) + lines.size).build()
        if (!Chat.visible) nm.notify(CHAT_ID, note)
    }
}

/** Reconcile the history cursor if the live chat is stopped or silent. */
class MessageJob : JobService() {
    private val handler = Handler(Looper.getMainLooper())
    private var socket: WebSocket? = null
    private var current: JobParameters? = null

    override fun onStartJob(params: JobParameters): Boolean {
        if (!ChatAlerts.needsCatchUp()) return false
        val prefs = pairing()
        val address = prefs.getString("url", null) ?: return false
        val token = prefs.getString("token", null) ?: return false
        current = params
        val client = OkHttpClient.Builder().followRedirects(false).build()
        socket = client.newWebSocket(Request.Builder().url(address).build(), object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) { webSocket.send(token) }
            override fun onMessage(webSocket: WebSocket, text: String) {
                val (data, items) = runCatching {
                    val data = JSONObject(text)
                    val history = data.getJSONArray("history")
                    data to List(history.length()) { Line(history.getJSONObject(it)) }
                }.getOrNull() ?: return
                handler.post {
                    if (socket !== webSocket) return@post
                    if (ChatAlerts.needsCatchUp() && prefs.getString("token", null) == token) {
                        ChatAlerts.delivery(this@MessageJob, data)
                        val last = prefs.getLong("last", -1)
                        ChatAlerts.incoming(this@MessageJob, items, last)
                        items.lastOrNull()?.takeIf { it.id > last }?.let { prefs.edit { putLong("last", it.id) } }
                    }
                    finish(params)
                }
            }
            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                handler.post { finish(params, retry = code != 4001) }
            }
            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                handler.post { finish(params, retry = true) }
            }
        })
        handler.postDelayed({ finish(params, retry = true) }, 30000)
        return true
    }

    private fun finish(params: JobParameters, retry: Boolean = false) {
        if (current !== params) return
        onStopJob(params)
        jobFinished(params, retry && ChatAlerts.needsCatchUp())
    }

    override fun onStopJob(params: JobParameters): Boolean {
        current = null
        handler.removeCallbacksAndMessages(null)
        socket?.cancel()
        socket = null
        return false
    }
}
