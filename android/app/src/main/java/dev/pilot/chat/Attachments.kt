package dev.pilot.chat

import android.content.Context
import android.graphics.Bitmap
import android.graphics.ImageDecoder
import android.graphics.pdf.PdfRenderer
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.provider.OpenableColumns
import android.text.format.Formatter
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.graphics.createBitmap
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.first
import okio.Buffer
import okio.ByteString
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.util.concurrent.ConcurrentHashMap

object Attachments {
    const val maxUpload = 10 * 1024 * 1024L
    const val maxSize = 20 * 1024 * 1024L
    val available = mutableStateMapOf<Long, File>()
    val sizes = mutableStateMapOf<Long, Long>()
    val progress = mutableStateMapOf<Long, Long>()
    private val transfers = ConcurrentHashMap<Long, Transfer>()
    private val cancelledPreviews = mutableSetOf<Long>()
    private var upload: File? = null
    private val main = Handler(Looper.getMainLooper())
    private class Transfer(val path: File, val size: Long) {
        var offset = 0L
        val out = FileOutputStream(path)
    }

    fun disconnected() {
        uploaded(0)
        progress.keys.toList().forEach { cancel(it) }
    }

    fun clear(context: Context) {
        disconnected()
        available.clear()
        sizes.clear()
        cancelledPreviews.clear()
        File(context.cacheDir, "attachments").deleteRecursively()
    }

    private fun directory(context: Context) = File(context.cacheDir, "attachments").apply { mkdirs() }

    // Keep an exact private copy, matched to the server's receipt even for identical filenames.
    suspend fun send(context: Context, uri: Uri): Boolean {
        // Android can stop the service while the system picker covers the activity.
        val caption = Chat.input
        if (!Chat.online) withTimeoutOrNull(15000) {
            snapshotFlow { Chat.online || !Chat.paired }.first { it }
        }
        val socket = Chat.socket ?: return false
        if (caption != Chat.input) return false
        if (!Chat.online || Chat.pending) return false
        Chat.beginInput()
        var staged: File? = null
        try {
            val payload = withContext(Dispatchers.IO) {
                val file = File.createTempFile("send-", ".part", directory(context))
                staged = file
                prepare(context, uri, caption, file)
            }
            if (socket !== Chat.socket || !socket.send(payload)) return false
            upload = staged
            staged = null
            Chat.scrollEpoch++
            return true
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (_: Exception) {
            return false
        } finally {
            staged?.delete()
            if (socket === Chat.socket && upload == null) Chat.finishInput(false)
        }
    }

    private fun prepare(context: Context, uri: Uri, caption: String, copy: File): ByteString {
        val resolver = context.contentResolver
        val name = resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)
            ?.use { if (it.moveToFirst()) it.getString(0) else null } ?: "Datei"
        val frame = Buffer().writeUtf8("U" + JSONObject().put("name", name).put("caption", caption) + "\n")
        val input = resolver.openInputStream(uri) ?: throw java.io.IOException()
        input.use {
            copy.outputStream().use { out ->
                val buf = ByteArray(32768)
                var count = 0
                while (true) {
                    val n = input.read(buf)
                    if (n <= 0) break
                    count += n
                    if (count > maxUpload) throw java.io.IOException()
                    out.write(buf, 0, n)
                    frame.write(buf, 0, n)
                }
                if (count == 0) throw java.io.IOException()
            }
        }
        return frame.readByteString()
    }

    fun uploaded(id: Long) {
        val file = upload ?: return
        upload = null
        val ready = File(file.parentFile, "$id")
        if (id > 0 && file.renameTo(ready)) available[id] = ready else file.delete()
    }

    fun restore(context: Context, line: Line) {
        if (line.id <= 0 || (line.size <= 0 && !line.telegramOnly)) return
        val cached = File(directory(context), "${line.id}")
        if (cached.isFile && (line.size <= 0 || cached.length() == line.size)) available[line.id] = cached
    }

    fun download(context: Context, id: Long, size: Long, automatic: Boolean = false) {
        if (id in progress || size !in 1..maxSize) return
        if (automatic && id in cancelledPreviews) return
        cancelledPreviews.remove(id)
        val dir = directory(context)
        val task = runCatching { Transfer(File(dir, "$id.part"), size) }.getOrNull()
        if (task == null) {
            Toast.makeText(context, "Kein Speicher verfügbar.", Toast.LENGTH_SHORT).show()
            return
        }
        transfers[id] = task
        progress[id] = 0
        if (!Chat.transmit(JSONObject().put("op", "download").put("file", id))) cancel(id)
    }

    fun cancel(id: Long, byUser: Boolean = false) {
        val task = transfers.remove(id) ?: return
        if (byUser) cancelledPreviews.add(id)
        progress.remove(id)
        runCatching { task.out.close() }
        task.path.delete()
        Chat.transmit(JSONObject().put("op", "cancelDownload").put("file", id))
    }

    fun chunk(context: Context, bytes: ByteArray) {
        val end = bytes.indexOf(10.toByte())
        if (end !in 2..64) return
        val header = String(bytes, 1, end - 1).split(',')
        val id = header.first().toLongOrNull() ?: return
        val task = transfers[id] ?: return
        val n = bytes.size - end - 1
        runCatching {
            require(header[1].toLong() == task.offset && header[2].toLong() == task.size && task.offset + n <= task.size)
            task.out.write(bytes, end + 1, n)
            task.offset += n
            val received = task.offset
            main.post { if (transfers[id] === task) progress[id] = received }
        }.onFailure {
            main.post {
                if (transfers[id] === task) {
                    cancel(id)
                    Toast.makeText(context, "Download unterbrochen.", Toast.LENGTH_SHORT).show()
                }
            }
        }
    }

    fun event(context: Context, data: JSONObject) {
        val id = data.getLong("file")
        when (data.getString("fileEvent")) {
            "size" -> sizes[id] = data.getLong("size")
            "done" -> {
                val task = transfers.remove(id) ?: return
                progress.remove(id)
                val ready = File(task.path.parentFile, "$id")
                val saved = runCatching {
                    task.out.close()
                    task.offset == task.size && task.path.renameTo(ready)
                }.getOrDefault(false)
                if (saved) available[id] = ready else {
                    task.path.delete()
                    Toast.makeText(context, "Datei unvollständig.", Toast.LENGTH_SHORT).show()
                }
            }
            "failed" -> {
                cancel(id)
                sizes[id] = -1
                Toast.makeText(context, "Datei zurzeit nicht verfügbar.", Toast.LENGTH_SHORT).show()
            }
        }
    }
}

@Composable
fun AttachButton() {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri: Uri? ->
        if (uri == null) return@rememberLauncherForActivityResult
        scope.launch {
            if (!Attachments.send(ctx, uri)) {
                Toast.makeText(ctx, "Upload fehlgeschlagen · maximal 10 MB", Toast.LENGTH_LONG).show()
            }
        }
    }
    IconButton({
        if (Chat.active in Chat.questions) Chat.notice = "Bitte beantworte zuerst die offene Frage."
        else pick.launch(arrayOf("*/*"))
    }, Modifier.size(38.dp),
        enabled = Chat.online && !Chat.pending && Chat.input.length <= 1000) {
        Icon(Icons.Default.AttachFile, "Foto oder Datei senden", tint = LocalContentColor.current.copy(.75f))
    }
}

private val pictures = setOf("png", "jpg", "jpeg", "webp", "gif", "bmp", "heic", "heif", "avif")

private fun preview(file: File, pdf: Boolean): Bitmap? = runCatching {
    if (pdf) {
        ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY).use { fd ->
            PdfRenderer(fd).use { doc ->
                doc.openPage(0).use { page ->
                    val scale = 800f / maxOf(1, page.width, page.height)
                    val bitmap = createBitmap((page.width * scale).toInt().coerceAtLeast(1),
                        (page.height * scale).toInt().coerceAtLeast(1))
                    bitmap.eraseColor(android.graphics.Color.WHITE)
                    page.render(bitmap, null, null, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
                    bitmap
                }
            }
        }
    } else ImageDecoder.decodeBitmap(ImageDecoder.createSource(file)) { decoder, info, _ ->
        decoder.setTargetSampleSize(((maxOf(info.size.width, info.size.height) + 799) / 800).coerceAtLeast(1))
    }
}.getOrNull()

@OptIn(androidx.compose.foundation.ExperimentalFoundationApi::class)
@Composable
fun Attachment(line: Line, actions: () -> Unit, search: Regex? = null) {
    val ctx = LocalContext.current
    val file = Attachments.available[line.id]?.takeIf { it.exists() }
    val total = file?.length() ?: Attachments.sizes[line.id] ?: line.size
    val received = Attachments.progress[line.id]
    val scope = rememberCoroutineScope()
    val save = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("*/*")) { uri ->
        if (uri != null && file != null) scope.launch {
            val ok = withContext(Dispatchers.IO) {
                runCatching { ctx.contentResolver.openOutputStream(uri)!!.use { out -> file.inputStream().use { it.copyTo(out) } } }.isSuccess
            }
            Toast.makeText(ctx, if (ok) "Gespeichert" else "Speichern fehlgeschlagen", Toast.LENGTH_SHORT).show()
        }
    }
    val sent = line.role == "userfile"
    val extension = line.text.substringAfterLast('.', "").lowercase()
    val picture = extension in pictures
    val pdf = sent && extension == "pdf"
    val image by produceState<Bitmap?>(null, file) {
        value = if (file != null && (picture || pdf)) withContext(Dispatchers.IO) { preview(file, pdf) } else null
    }
    fun info() { Chat.transmit(JSONObject().put("op", "fileInfo").put("file", line.id)) }
    LaunchedEffect(line.id, Chat.online, total, line.telegramOnly) {
        if (file == null) Attachments.restore(ctx, line)
        if (line.telegramOnly || !Chat.online || Attachments.available[line.id]?.isFile == true) return@LaunchedEffect
        if (total == 0L) info()
        else if (sent && picture && total in 1..Attachments.maxUpload) {
            // A card can arrive before its upload receipt. Prefer that copy over a second transfer.
            snapshotFlow { !Chat.pending && Chat.visible }.first { it }
            if (Attachments.available[line.id]?.isFile != true) Attachments.download(ctx, line.id, total, automatic = true)
        }
    }
    val fraction by animateFloatAsState(if (received != null && total > 0) received.toFloat() / total else 0f,
        tween(100), label = "Dateiempfang")
    val size = Formatter.formatShortFileSize(ctx, total.coerceAtLeast(0))
    Column(Modifier.combinedClickable(onLongClick = actions, onClick = {
        when {
            file != null -> save.launch(line.text)
            line.telegramOnly -> Unit
            received != null -> Attachments.cancel(line.id, byUser = true)
            total <= 0 -> info()
            Chat.online -> Attachments.download(ctx, line.id, total)
        }
    })) {
        image?.let { Image(it.asImageBitmap(), "Vorschau: ${line.text}",
            Modifier.heightIn(max = 240.dp).clip(RoundedCornerShape(12.dp))) }
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(vertical = 3.dp)) {
            val ink = LocalContentColor.current
            Box(Modifier.size(46.dp).background(ink.copy(.13f), CircleShape), contentAlignment = Alignment.Center) {
                if (received != null) CircularProgressIndicator({ fraction }, Modifier.fillMaxSize().padding(1.dp),
                    color = ink, trackColor = ink.copy(.12f), strokeWidth = 2.8.dp)
                Icon(when {
                    file != null && pdf -> Icons.Default.PictureAsPdf
                    file != null && sent && !picture -> Icons.Default.Description
                    file != null -> Icons.Default.SaveAlt
                    received != null -> Icons.Default.Close
                    line.telegramOnly || total > Attachments.maxSize -> Icons.Default.Description
                    else -> Icons.Default.ArrowDownward
                }, when {
                    received != null -> "Abbrechen"
                    file == null && (line.telegramOnly || total > Attachments.maxSize) -> "Download nicht verfügbar"
                    file == null -> "Herunterladen"
                    else -> "Speichern"
                })
            }
            Column(Modifier.padding(start = 10.dp)) {
                SearchText(line.text, search, maxLines = if (search == null) 2 else Int.MAX_VALUE,
                    overflow = TextOverflow.Ellipsis)
                Text(when {
                    file != null -> "$size · Speichern unter …"
                    line.telegramOnly -> "Nur in Telegram verfügbar"
                    received != null -> "${Formatter.formatShortFileSize(ctx, received)} / $size"
                    total < 0 -> "Erneut versuchen"
                    total == 0L -> if (Chat.online) "Größe abrufen …" else "Offline"
                    total > Attachments.maxSize -> if (Chat.androidOnly) "$size · Download bis 20 MiB"
                        else "$size · Über Telegram öffnen"
                    else -> "$size · Herunterladen"
                }, color = ink.copy(.72f), style = MaterialTheme.typography.labelSmall)
            }
        }
        if (line.detail.isNotBlank()) SearchText(line.detail, search, Modifier.padding(top = 4.dp))
    }
}
