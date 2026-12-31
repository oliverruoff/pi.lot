package dev.pilot.chat

import android.graphics.BitmapFactory
import androidx.activity.compose.BackHandler
import androidx.compose.animation.animateContentSize
import androidx.compose.animation.core.*
import androidx.compose.foundation.*
import androidx.compose.foundation.gestures.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.draw.*
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.isSpecified
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import androidx.compose.ui.window.*
import kotlinx.coroutines.delay
import org.json.*
import kotlin.math.roundToInt

data class WindowInfo(val id: String, val name: String, val origin: String, val login: Boolean,
                      val busy: Boolean, val mine: Boolean, val verification: Boolean, val accounts: List<Account>,
                      val autoLogin: Boolean = false, val loginStatus: String = "", val loginRunning: Boolean = false) {
    val requested get() = (login || verification) && !busy && !loginRunning
    val requestText get() = when {
        !login -> "Please complete the check in the live browser."
        accounts.isNotEmpty() -> "Please choose an account so I can sign in."
        else -> "I need your sign-in details to continue. Please use the secure form."
    }
}
data class Frame(val id: String, val bitmap: ImageBitmap, val x: Int, val y: Int)
data class Pointer(val x: Float, val y: Float, val click: Boolean, val event: Long)

object Live {
    var windows by mutableStateOf(listOf<WindowInfo>())
    var frame by mutableStateOf<Frame?>(null)
    var selected by mutableStateOf("")
    var hidden by mutableStateOf(false)
    var expanded by mutableStateOf(false)
    var pointer by mutableStateOf<Pointer?>(null)

    fun send(op: String, id: String = selected, vararg fields: Pair<String, Any>) {
        val obj = JSONObject().put("op", op).put("id", id)
        fields.forEach { obj.put(it.first, it.second) }
        Chat.transmit(obj)
    }

    fun cursor(data: JSONObject) {
        if (data.getString("cursor") != selected) return
        pointer = Pointer(data.getDouble("x").toFloat(), data.getDouble("y").toFloat(),
            data.optBoolean("click"), System.nanoTime())
    }

    fun watch() {
        if (Chat.online) send("watch", if (Chat.visible && !hidden) selected else "", "motion" to true)
    }

    fun select(id: String) {
        if (selected != id) { frame = null; pointer = null }
        selected = id
        hidden = false
        watch()
    }

    fun clear() {
        frame = null
        pointer = null
        windows = emptyList()
        selected = ""
        expanded = false
        hidden = false
    }

    fun update(array: JSONArray) {
        val previous = windows
        windows = List(array.length()) {
            val w = array.getJSONObject(it)
            WindowInfo(w.getString("id"), w.getString("name"), w.getString("origin"),
                w.getBoolean("login"), w.getBoolean("busy"), w.getBoolean("mine"), w.optBoolean("verification"),
                Vault.entries(w.optJSONArray("accounts") ?: JSONArray()),
                w.optBoolean("autoLogin"), w.optString("loginStatus"), w.optBoolean("loginRunning"))
        }
        if (windows.isEmpty()) { clear(); return }
        val started = windows.firstOrNull { w ->
            w.mine && w.login && previous.none { it.id == w.id && it.mine && it.login }
        }
        val fresh = windows.lastOrNull { w -> previous.none { it.id == w.id } }
        if (started != null) select(started.id)
        else if (windows.none { it.id == selected } || (fresh != null && !expanded)) select((fresh ?: windows.last()).id)
        val current = windows.first { it.id == selected }
        val before = previous.find { it.id == selected }
        when {
            current.requested && before?.requested != true -> expanded = false
            before?.login == true && !current.login && !current.busy -> expanded = false
            current.mine && !current.loginRunning && (before?.loginRunning == true || started != null) -> {
                if (hidden) select(current.id)
                expanded = true
            }
        }
        if (current.busy && !current.mine) frame = null
    }

    fun decode(bytes: ByteArray): Frame? {
        val end = bytes.indexOf(10.toByte())
        if (end !in 1..64) return null
        val fields = String(bytes, 0, end).split(",")
        if (fields.size != 3) return null
        val bitmap = BitmapFactory.decodeByteArray(bytes, end + 1, bytes.size - end - 1) ?: return null
        return Frame(fields[0], bitmap.asImageBitmap(), fields[1].toIntOrNull() ?: -1, fields[2].toIntOrNull() ?: -1)
    }
}

@Composable
private fun CursorOverlay() {
    val p = Live.pointer
    val x by animateFloatAsState(p?.x ?: 560f, tween(230, easing = FastOutSlowInEasing), label = "Pointer X")
    val y by animateFloatAsState(p?.y ?: 360f, tween(230, easing = FastOutSlowInEasing), label = "Pointer Y")
    val ring = remember { Animatable(1f) }
    val alpha = remember { Animatable(0f) }
    LaunchedEffect(p) {
        ring.snapTo(1f)
        if (p == null) { alpha.snapTo(0f); return@LaunchedEffect }
        alpha.snapTo(1f)
        if (p.click) {
            delay(175)
            ring.snapTo(0f)
            ring.animateTo(1f, tween(580))
        }
        delay(1300)
        alpha.animateTo(0f, tween(400))
    }
    Canvas(Modifier.fillMaxSize()) {
        val at = Offset(size.width * x / 1120, size.height * y / 720)
        val k = 1.dp.toPx()
        val pulse = ring.value
        drawCircle(Color(0xffffb452).copy(alpha = (1 - pulse) * .38f), k * (6 + pulse * 17), at)
        drawCircle(Color.White.copy(alpha = 1 - pulse), k * (6 + pulse * 17), at, style = Stroke(k * 1.8f))
        val path = Path().apply {
            listOf(0 to 0, 2 to 16, 5 to 12, 9 to 18, 12 to 16, 8 to 10, 14 to 10)
                .forEachIndexed { index, (dx, dy) ->
                    if (index == 0) moveTo(at.x, at.y) else lineTo(at.x + dx * k, at.y + dy * k)
                }
            close()
        }
        drawPath(path, Color.White.copy(alpha = alpha.value), style = Stroke(2.6f * k, join = StrokeJoin.Round))
        drawPath(path, Color(0xff192936).copy(alpha = alpha.value))
    }
}

@Composable
fun BrowserOverlay(top: Dp, bottom: Dp) {
    val w = Live.windows.firstOrNull { it.id == Live.selected } ?: return
    val large = Live.expanded
    var position by remember { mutableStateOf<Offset?>(null) }
    BackHandler(large) { Live.expanded = false }
    if (Live.hidden) {
        Box(Modifier.fillMaxSize().padding(top = top, end = 8.dp), contentAlignment = Alignment.TopEnd) {
            Button({ Live.select(w.id) }) { Text("● Live · ${Live.windows.size}") }
        }
        return
    }
    var closing by remember(w.id) { mutableStateOf(false) }
    var closeSession by remember(closing) { mutableStateOf(false) }
    if (closing) AlertDialog(onDismissRequest = { closing = false }, title = { Text("Close tab?") },
        text = {
            Column {
                Text(w.origin)
                CheckOption("Close all tabs for “${w.name}” and clear browsing data for this session",
                    closeSession) { closeSession = it }
            }
        },
        confirmButton = { TextButton({
            Live.send(if (closeSession) "close-session" else "close", w.id)
            closing = false
        }) { Text("Close") } },
        dismissButton = { TextButton({ closing = false }) { Text("Cancel") } })
    BoxWithConstraints(Modifier.fillMaxSize().padding(top = top, bottom = bottom).padding(horizontal = 8.dp)) {
        var measured by remember { mutableStateOf(IntSize.Zero) }
        val xMax = (constraints.maxWidth - measured.width).coerceAtLeast(0).toFloat()
        val yMax = (constraints.maxHeight - measured.height).coerceAtLeast(0).toFloat()
        val at = position ?: Offset(xMax, 0f)
        val pos = Offset(at.x.coerceIn(0f, xMax), at.y.coerceIn(0f, yMax))
        val drag = if (large) Modifier else Modifier.pointerInput(xMax, yMax) {
            detectDragGestures { event, delta ->
                event.consume()
                val next = (position ?: Offset(xMax, 0f)) + delta
                position = Offset(next.x.coerceIn(0f, xMax), next.y.coerceIn(0f, yMax))
            }
        }
        val layout = if (large) Modifier.fillMaxSize()
        else Modifier.offset { IntOffset(pos.x.roundToInt(), pos.y.roundToInt()) }
            .width(minOf(268.dp, maxWidth * .73f)).onSizeChanged { measured = it }.then(drag)
        Surface(layout.animateContentSize(), shape = RoundedCornerShape(18.dp), color = Color(0xff172c3a),
            contentColor = Color.White, shadowElevation = 12.dp) {
            Column {
                Row(Modifier.fillMaxWidth().padding(start = 11.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("● LIVE", color = Color(0xffffb572), fontSize = 11.sp)
                    Text(w.origin.removePrefix("https://"), Modifier.weight(1f).padding(horizontal = 5.dp),
                        fontSize = 12.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    IconButton({ Live.expanded = !large }, Modifier.size(36.dp)) {
                        Icon(if (large) Icons.Default.FullscreenExit else Icons.Default.Fullscreen, "Resize")
                    }
                    IconButton({ Live.expanded = false; Live.hidden = true; Live.frame = null; Live.watch() },
                        Modifier.size(36.dp)) { Icon(Icons.Default.Remove, "Hide") }
                    IconButton({ closing = true }, Modifier.size(34.dp), enabled = !w.busy || w.mine) {
                        Icon(Icons.Default.Close, "Close tab")
                    }
                }
                if (Live.windows.size > 1) {
                    Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 6.dp)) {
                        Live.windows.forEachIndexed { index, window ->
                            Text("${index + 1} · ${window.name.take(14)}", Modifier.clip(RoundedCornerShape(10.dp))
                                .background(if (w == window) Color(0xff9d5024) else Color.Transparent)
                                .clickable { Live.select(window.id) }.padding(9.dp, 6.dp), fontSize = 12.sp)
                        }
                    }
                }
                val frame = Live.frame?.takeIf { it.id == w.id }
                val controls = large && w.mine && !w.loginRunning
                var zoom by remember(w.id, large) { mutableFloatStateOf(1f) }
                var pan by remember(w.id, large) { mutableStateOf(Offset.Zero) }
                val area = if (large) Modifier.weight(1f).fillMaxWidth() else Modifier.fillMaxWidth()
                Box(area.clipToBounds().background(Color.Black), contentAlignment = Alignment.Center) {
                    val transform = if (large) Modifier.pointerInput(w.id, controls) {
                        awaitEachGesture {
                            awaitFirstDown(requireUnconsumed = false)
                            do {
                                val event = awaitPointerEvent()
                                if (event.changes.count { it.pressed } >= 2 || zoom > 1f) {
                                    val next = (zoom * event.calculateZoom()).coerceIn(1f, 4f)
                                    val center = event.calculateCentroid(useCurrent = false)
                                    if (center.isSpecified) {
                                        val pivot = center - Offset(size.width / 2f, size.height / 2f)
                                        val move = pan + event.calculatePan() + (pivot - pan) * (1f - next / zoom)
                                        val dx = size.width * (next - 1f) / 2
                                        val dy = size.height * (next - 1f) / 2
                                        pan = Offset(move.x.coerceIn(-dx, dx), move.y.coerceIn(-dy, dy))
                                        zoom = next
                                        event.changes.forEach { if (it.position != it.previousPosition) it.consume() }
                                    }
                                }
                            } while (event.changes.any { it.pressed })
                        }
                    } else Modifier
                    val touch = if (controls && frame != null) Modifier.pointerInput(w.id) {
                        detectTapGestures { p -> Live.send("click", w.id, "x" to p.x * 1120 / size.width, "y" to p.y * 720 / size.height) }
                    }.pointerInput(w.id, zoom == 1f) {
                        if (zoom == 1f) detectVerticalDragGestures { e, dy ->
                            e.consume()
                            Live.send("scroll", w.id, "dy" to -dy * 720 / size.height)
                        }
                    } else Modifier.clickable { Live.expanded = true }
                    Box(Modifier.aspectRatio(1120f / 720).then(transform).graphicsLayer {
                        scaleX = zoom; scaleY = zoom; translationX = pan.x; translationY = pan.y
                    }.then(touch), contentAlignment = Alignment.Center) {
                        if (frame == null) Text(if (w.busy && !w.mine) "Another device has control" else "Connecting…")
                        else {
                            Image(frame.bitmap, "Live browser", Modifier.fillMaxSize())
                            CursorOverlay()
                        }
                    }
                    if (zoom > 1f) FilledTonalButton({ zoom = 1f; pan = Offset.Zero },
                        Modifier.align(Alignment.TopEnd).padding(6.dp)) { Text("1:1") }
                }
                if (w.loginStatus.isNotBlank()) {
                    Text(w.loginStatus, Modifier.padding(horizontal = 12.dp, vertical = 6.dp),
                        style = MaterialTheme.typography.bodyMedium, color = Color(0xffffd6a5))
                }
                if (large) {
                    if (controls) ControlBar(w)
                    Button({ Live.send(if (controls) "release" else "take", w.id) },
                        Modifier.fillMaxWidth().padding(horizontal = 10.dp), enabled = !w.busy || w.mine) {
                        Text(if (controls) "Return control to pi.lot" else "Take control")
                    }
                }
            }
        }
    }
}

@Composable
private fun ControlBar(w: WindowInfo) {
    var value by remember(w.id) { mutableStateOf("") }
    Row(Modifier.padding(6.dp), verticalAlignment = Alignment.CenterVertically) {
        key(w.id) {
            PasswordField(value, Modifier.weight(1f), label = null, placeholder = "Enter text",
            colors = OutlinedTextFieldDefaults.colors(focusedTextColor = Color.White, unfocusedTextColor = Color.White,
                focusedPlaceholderColor = Color(0xffc7dae3), unfocusedPlaceholderColor = Color(0xffc7dae3),
                focusedBorderColor = Color(0xffffb571), cursorColor = Color(0xffffb571),
                focusedTrailingIconColor = Color.White, unfocusedTrailingIconColor = Color.White)) { value = it }
        }
        IconButton({ Live.send("type", w.id, "text" to value); value = "" }) { Icon(Icons.Default.Keyboard, "Insert text") }
        IconButton({ Live.send("key", w.id, "key" to "Backspace") }) { Icon(Icons.Default.Backspace, "Backspace") }
        IconButton({ Live.send("key", w.id, "key" to "Enter") }) { Icon(Icons.Default.KeyboardReturn, "Enter") }
    }
}

@Composable
private fun CheckOption(label: String, checked: Boolean, change: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp)
        .toggleable(checked, role = Role.Checkbox, onValueChange = change),
        verticalAlignment = Alignment.CenterVertically) {
        Checkbox(checked, null, Modifier.padding(horizontal = 12.dp))
        Text(label)
    }
}

@Composable
fun LoginDialog(w: WindowInfo, close: () -> Unit) {
    var user by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var rememberLogin by remember { mutableStateOf(false) }
    AlertDialog(onDismissRequest = close, properties = DialogProperties(securePolicy = SecureFlagPolicy.SecureOn),
        title = { Text("Sign in to the website") }, text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(w.origin, fontSize = 16.sp)
                Text("Check the address. Your server sends your credentials directly to this website.")
                Text(if (w.autoLogin) "I’ll sign in and continue automatically. I’ll ask if you need to verify your identity."
                    else "Tap Next if asked, finish signing in and return control to pi.lot.")
                w.accounts.forEach { account ->
                    FilledTonalButton({
                        Live.select(w.id)
                        Live.expanded = true
                        Live.send("login", w.id, "origin" to w.origin, "entry" to account.id)
                        close()
                    }) {
                        Icon(Icons.Default.Lock, null)
                        Text(" ${account.user.ifEmpty { "From vault" }}")
                    }
                }
                OutlinedTextField(user, { user = it }, label = { Text("Email or username") }, singleLine = true)
                PasswordField(password) { password = it }
                CheckOption("Save in pi.lot vault", rememberLogin) { rememberLogin = it }
                if (w.autoLogin) Text(VAULT_REUSE_NOTICE, style = MaterialTheme.typography.bodySmall)
            }
        }, confirmButton = {
            TextButton({
                Live.select(w.id)
                Live.expanded = true
                Live.send("login", w.id, "origin" to w.origin, "user" to user, "password" to password,
                    "remember" to rememberLogin)
                password = ""
                close()
            }, enabled = password.isNotEmpty() && w.origin.startsWith("https://")) {
                Text(if (w.autoLogin) "Sign in" else "Fill in")
            }
        }, dismissButton = {
            TextButton({ Live.select(w.id); Live.expanded = true; Live.send("take", w.id); close() }) { Text("Take control") }
        })
}
