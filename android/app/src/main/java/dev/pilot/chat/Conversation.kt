package dev.pilot.chat

import android.content.Intent
import android.graphics.ImageDecoder
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.*
import androidx.compose.animation.core.MutableTransitionState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.*
import androidx.compose.foundation.interaction.DragInteraction
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.foundation.shape.*
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.draw.*
import androidx.compose.ui.focus.*
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.translate
import androidx.compose.ui.layout.*
import androidx.compose.ui.platform.*
import androidx.compose.ui.text.*
import androidx.compose.ui.text.font.*
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import androidx.core.content.edit
import androidx.core.net.toUri
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.first
import java.text.SimpleDateFormat
import java.util.*

private val amber = Color(0xffbb501a)
val retro = FontFamily(Font(R.font.vt323))

@Composable
private fun SessionList(modifier: Modifier, close: () -> Unit) {
    val accent = MaterialTheme.colorScheme.primary
    LazyColumn(modifier) {
        items(Chat.sessions.keys.sortedDescending(), key = { it }) { n ->
            Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp))
                .background(if (n == Chat.active) accent.copy(.14f) else Color.Transparent)
                .clickable(enabled = Chat.online) {
                    if (n != Chat.active) Chat.send("/session $n")
                    close()
                }.padding(12.dp), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(Chat.sessions[n].orEmpty().takeUnless { it.isBlank() || it == "Untitled" }
                        ?: Chat.lines.firstOrNull { it.role == "user" && it.session == n }?.text?.take(48)
                        ?: "New session", maxLines = 2, fontWeight = FontWeight.Medium)
                    Text("#$n", fontSize = 12.sp, color = accent)
                }
                if (n == Chat.active) Icon(Icons.Default.Check, "Active", tint = accent)
            }
        }
    }
}

@Composable
private fun Wallpaper(value: String, dark: Boolean) {
    val context = LocalContext.current
    val custom by produceState<ImageBitmap?>(null, value) {
        this.value = null
        if (value.startsWith("content:")) this.value = withContext(Dispatchers.IO) {
            runCatching {
                ImageDecoder.decodeBitmap(ImageDecoder.createSource(context.contentResolver, value.toUri())) { d, info, _ ->
                    d.setTargetSampleSize((maxOf(info.size.width, info.size.height) / 1800).coerceAtLeast(1))
                }.asImageBitmap()
            }.getOrNull()
        }
    }
    val fill = Modifier.fillMaxSize()
    when {
        value == "plain" -> Box(fill.background(if (dark) Color(0xff112837) else Color(0xffdbe9ee)))
        custom != null -> Image(custom!!, null, fill, contentScale = ContentScale.Crop)
        else -> AirfieldWallpaper(fill)
    }
    Box(fill.background(Color(0xff0f2333).copy(alpha = if (dark) .4f else .08f)))
}

// Only the scrolling layer is masked; the wallpaper and controls retain their contrast.
private fun Modifier.fadedEdges(top: Dp, bottom: Dp) =
    graphicsLayer { compositingStrategy = CompositingStrategy.Offscreen }.drawWithCache {
        val h = size.height
        val t = top.toPx().coerceAtMost(h * .46f)
        val b = bottom.toPx().coerceAtMost(h * .46f)
        val shade = Color(0x80102636)
        val topMask = Brush.verticalGradient(listOf(Color.Transparent, Color.Black), 0f, t)
        val topTint = Brush.verticalGradient(listOf(shade, Color.Transparent), 0f, t)
        val bottomMask = Brush.verticalGradient(listOf(Color.Black, Color.Transparent), 0f, b)
        val bottomTint = Brush.verticalGradient(listOf(Color.Transparent, shade), 0f, b)
        val topSize = Size(size.width, t)
        val bottomSize = Size(size.width, b)
        onDrawWithContent {
            drawContent()
            drawRect(topTint, size = topSize, blendMode = BlendMode.SrcAtop)
            drawRect(topMask, size = topSize, blendMode = BlendMode.DstIn)
            translate(top = h - b) {
                drawRect(bottomTint, size = bottomSize, blendMode = BlendMode.SrcAtop)
                drawRect(bottomMask, size = bottomSize, blendMode = BlendMode.DstIn)
            }
        }
    }

@Composable
private fun PilotHeader(chrome: Color, ink: Color, sessions: () -> Unit, menu: (String) -> Unit, forget: () -> Unit) {
    var expanded by remember { mutableStateOf(false) }
    val openVault = rememberOpenVault()
    val last = Chat.lines.lastOrNull()
    val draft = Chat.lines.lastOrNull { it.role == "draft" && it.session == Chat.active }
    var idle by remember { mutableStateOf(false) }
    LaunchedEffect(last?.bubble, last?.role, Chat.input.isEmpty()) {
        idle = false
        if (Chat.input.isEmpty()) {
            val now = System.currentTimeMillis()
            delay(((last?.ts ?: now / 1000) * 1000 + 90000 - now).coerceIn(0, 90000))
            idle = true
        }
    }
    val pose = when {
        draft?.phase == "writing" -> 2
        draft != null -> 1
        idle -> 3
        else -> 0
    }
    Row(Modifier.statusBarsPadding().padding(6.dp).fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(7.dp), verticalAlignment = Alignment.CenterVertically) {
        Row(Modifier.weight(1f).shadow(3.dp, CircleShape).background(chrome).clickable(onClick = sessions)
            .padding(3.dp), verticalAlignment = Alignment.CenterVertically) {
            PilotAnimation(pose, Modifier.size(56.dp))
            Column(Modifier.weight(1f).padding(horizontal = 10.dp)) {
                val subtitle = when {
                    !Chat.online -> Chat.status
                    Chat.questions.containsKey(Chat.active) -> "Waiting for input"
                    draft?.phase == "writing" -> "Writing…"
                    draft != null -> "Working…"
                    else -> Chat.sessions[Chat.active].orEmpty().takeUnless { it.isBlank() || it == "Untitled" } ?: "New session"
                }
                Text("pi.lot", color = ink, fontWeight = FontWeight.Bold, fontSize = 17.sp, lineHeight = 19.sp)
                AnimatedContent("#${Chat.active} · $subtitle", label = "Activity") { title ->
                    Text(title, color = if (Chat.online) MaterialTheme.colorScheme.primary else ink.copy(.72f),
                        fontSize = 12.sp, lineHeight = 15.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
            Icon(Icons.Default.UnfoldMore, "Sessions", Modifier.padding(end = 11.dp).size(18.dp), tint = ink.copy(.7f))
        }
        Box {
            IconButton({ expanded = true }, Modifier.size(46.dp).shadow(2.dp, CircleShape).background(chrome)) {
                Icon(Icons.Default.MoreVert, "Menu", tint = ink)
            }
            DropdownMenu(expanded, { expanded = false }) {
                DropdownMenuItem({ Text("Search chat") }, { expanded = false; menu("search") },
                    leadingIcon = { Icon(Icons.Default.Search, null) })
                DropdownMenuItem({ Text("Appearance") }, { expanded = false; menu("style") }, leadingIcon = { Icon(Icons.Default.Palette, null) })
                DropdownMenuItem({ Text("Notifications") }, { expanded = false; menu("alerts") },
                    leadingIcon = { Icon(Icons.Default.Notifications, null) })
                DropdownMenuItem({ Text("Google account") }, { expanded = false; menu("google") },
                    leadingIcon = { Icon(Icons.Default.AccountCircle, null) }, enabled = Chat.online)
                DropdownMenuItem({ Text("Password vault") }, { expanded = false; openVault() },
                    leadingIcon = { Icon(Icons.Default.Lock, null) }, enabled = Chat.online)
                DropdownMenuItem({ Text("Sessions") }, { expanded = false; sessions() }, leadingIcon = { Icon(Icons.Default.Forum, null) })
                DropdownMenuItem({ Text("Cronjobs") }, { expanded = false; Chat.cronjobs = null; menu("cronjobs") },
                    leadingIcon = { Icon(Icons.Default.Schedule, null) }, enabled = Chat.online)
                DropdownMenuItem({ Text("Stop task") }, { expanded = false; Chat.send("/stop") },
                    leadingIcon = { Icon(Icons.Default.StopCircle, null) }, enabled = Chat.online)
                DropdownMenuItem({ Text("Sign out") }, { expanded = false; forget() },
                    leadingIcon = { Icon(Icons.Default.Logout, null) })
            }
        }
    }
}

@Composable
private fun PromptBar(modifier: Modifier, minHeight: Dp, chrome: Color, ink: Color, pixel: Boolean, fontSize: TextUnit,
                      focus: FocusRequester, focused: (Boolean) -> Unit, commands: () -> Unit, send: () -> Unit) {
    val face = if (pixel) retro else FontFamily.Default
    Row(modifier.fillMaxWidth().shadow(3.dp, RoundedCornerShape(26.dp)).background(chrome)
        .animateContentSize(tween(175), alignment = Alignment.BottomStart)
        .heightIn(min = minHeight).padding(4.dp),
        verticalAlignment = Alignment.CenterVertically) {
        IconButton(commands, Modifier.size(39.dp).background(amber, CircleShape)) {
            Icon(Icons.Default.Menu, "Open commands", tint = Color.White)
        }
        BasicTextField(Chat.editor, { if (it.text.length <= Chat.input.length || it.text.toByteArray().size <= 16000) Chat.editor = it },
            Modifier.weight(1f).focusRequester(focus).onFocusChanged { focused(it.isFocused) }
                .testTag("message").padding(horizontal = 10.dp, vertical = 6.dp),
            textStyle = TextStyle(color = ink, fontFamily = face, fontSize = fontSize),
            cursorBrush = SolidColor(MaterialTheme.colorScheme.primary), maxLines = 6,
            decorationBox = { field ->
                if (Chat.input.isEmpty()) Text("Message", color = ink.copy(.54f), fontFamily = face, fontSize = fontSize)
                field()
            })
        CompositionLocalProvider(LocalContentColor provides ink) { AttachButton() }
        if (!Chat.online) {
            val context = LocalContext.current
            IconButton({
                context.startService(Intent(context, ChatService::class.java).setAction("visible"))
            }, Modifier.size(39.dp).background(amber, CircleShape)) {
                Icon(Icons.Default.Refresh, "Reconnect", tint = Color.White)
            }
            return@Row
        }
        val ready = !Chat.pending && Chat.input.isNotBlank() && Chat.input.toByteArray().size <= 16000
        val color by animateColorAsState(if (ready) amber else ink.copy(.11f), label = "Send")
        IconButton(send, Modifier.size(39.dp).background(color, CircleShape), enabled = ready) {
            if (Chat.pending) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
            else Icon(Icons.AutoMirrored.Filled.Send, "Send", tint = if (ready) Color.White else ink.copy(.52f))
        }
    }
}

@Composable
private fun DayLabel(day: String, modifier: Modifier = Modifier) {
    Text(day, modifier.background(Color(0xd01a3040), CircleShape).padding(horizontal = 12.dp, vertical = 4.dp),
        color = Color.White, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
}

@Composable
private fun BoxScope.ScrollingDate(scroll: LazyListState, header: Dp, lines: List<Line>, date: SimpleDateFormat) {
    var show by remember { mutableStateOf(false) }
    LaunchedEffect(scroll.isScrollInProgress) {
        if (scroll.isScrollInProgress) show = true else {
            delay(1300)
            show = false
        }
    }
    val day by remember(lines) {
        derivedStateOf {
            val layout = scroll.layoutInfo
            // Reverse layout measures offsets from the bottom. Ignore the rows behind the header.
            val top = layout.viewportEndOffset - layout.afterContentPadding
            val key = layout.visibleItemsInfo.lastOrNull {
                it.offset < top && it.offset + it.size > 0
            }?.key
            lines.firstOrNull { it.bubble == key }?.let { date.format(Date(it.ts * 1000)) }
        }
    }
    AnimatedVisibility(show && day != null, Modifier.align(Alignment.TopCenter).padding(top = header),
        enter = fadeIn(tween(110)), exit = fadeOut(tween(200))) {
        day?.let { DayLabel(it, Modifier.testTag("floatingDate")) }
    }
}

@Composable
private fun BoxScope.Timeline(top: Dp, footer: Dp, dark: Boolean, pixel: Boolean, fontSize: TextUnit,
                              searching: Boolean, allowPull: Boolean, closeSearch: () -> Unit) {
    val scroll = rememberLazyListState()
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    val markwon = remember(context) { markdownRenderer(context) }
    val date = remember { SimpleDateFormat("MMMM d, yyyy", Locale.ENGLISH) }
    val time = remember { SimpleDateFormat("HH:mm", Locale.ENGLISH) }
    val lines = Chat.timeline.asReversed().filter { l -> l.role != "panel" || Panels.views.any { it.message == l.id } }
    val requests = Live.windows.filter { it.requested }
    val questions = Chat.questions.values.toList()
    var login by remember { mutableStateOf<WindowInfo?>(null) }
    var following by remember { mutableStateOf(true) }
    var searchHeight by remember { mutableStateOf(89.dp) }
    val header = top + if (searching) searchHeight + 12.dp else 76.dp
    var query by remember(searching) { mutableStateOf(ChatQuery()) }
    val hits = remember(lines, query) { if (query.pattern == null) emptyList() else lines.filter(query::matches) }
    var target by remember(query) { mutableStateOf<String?>(null) }
    val position = hits.indexOfFirst { it.bubble == target }.coerceAtLeast(0)
    val hit = hits.getOrNull(position)
    var matchY by remember(query, hit?.bubble) { mutableIntStateOf(AlignmentLine.Unspecified) }
    val atEnd by remember { derivedStateOf { !scroll.canScrollBackward } }
    LaunchedEffect(scroll) {
        scroll.interactionSource.interactions.collect { if (it is DragInteraction.Start) following = false }
    }
    LaunchedEffect(atEnd, scroll.isScrollInProgress, searching) {
        if (!searching && atEnd && !scroll.isScrollInProgress) following = true
    }
    LaunchedEffect(Chat.scrollEpoch) {
        if (!atEnd) scroll.animateScrollToItem(0)
        following = true
    }
    val leading = questions.size + Vault.proposals.size + requests.size
    val newest = lines.firstOrNull()?.bubble
    // Grow only newly inserted rows. Animating each neighbour's position independently
    // lets the bubbles overlap when the reply, a preview or a Markdown table changes size.
    val inserted = remember(newest, following, searching) {
        val previous = scroll.layoutInfo.visibleItemsInfo.firstOrNull()?.key
        if (following && !searching) lines.indexOfFirst { it.bubble == previous } else 0
    }
    val density = LocalDensity.current
    // Let a sent bubble start in the space released by the multiline editor.
    val released = remember(newest) {
        (scroll.layoutInfo.beforeContentPadding - with(density) { footer.roundToPx() }).coerceAtLeast(0)
    }
    // Override key anchoring before the first layout of a new row, only when following the tail.
    DisposableEffect(newest, leading, following, searching) {
        if (following && !searching) scroll.requestScrollToItem(0)
        onDispose {}
    }
    val hitIndex by rememberUpdatedState(if (hit == null) -1 else leading + lines.indexOf(hit))
    LaunchedEffect(query, hit?.bubble) {
        if (hit == null) return@LaunchedEffect
        following = false
        target = hit.bubble
        // Both the keyboard and Markdown table layout can resize after the first frame.
        // Stop centering as soon as the reader takes over.
        val centering = launch {
            snapshotFlow {
                val layout = scroll.layoutInfo
                val row = layout.visibleItemsInfo.firstOrNull { it.key == hit.bubble }
                    ?: return@snapshotFlow hitIndex to 0
                val height = layout.viewportSize.height - layout.beforeContentPadding - layout.afterContentPadding
                val focus = if (row.size <= height || matchY == AlignmentLine.Unspecified) row.size / 2
                    else matchY.coerceIn(0, row.size)
                row.index to (row.size - focus - height / 2)
            }.collect { (index, offset) -> if (index >= 0) scroll.requestScrollToItem(index, offset) }
        }
        scroll.interactionSource.interactions.first { it is DragInteraction.Start }
        centering.cancel()
    }
    val pull = rememberSessionPull(scroll, allowPull && leading == 0 && newest != null && login == null)
    LazyColumn(Modifier.fillMaxSize().testTag("timeline").then(pull.modifier)
        .fadedEdges(header - 6.dp, footer - 3.dp).liftForSessionPull(pull),
        state = scroll, reverseLayout = true,
        contentPadding = PaddingValues(9.dp, header, 9.dp, footer),
        verticalArrangement = Arrangement.spacedBy(5.dp, Alignment.Bottom)) {
        items(questions, key = { "question:${it.session}:${it.id}" }) { QuestionCard(it) }
        items(Vault.proposals, key = { "save:${it.id}" }) { VaultProposal(it) }
        items(requests, key = { "login:${it.id}" }) { w ->
            Surface(shape = RoundedCornerShape(18.dp), tonalElevation = 4.dp) {
                Row(Modifier.padding(12.dp), verticalAlignment = Alignment.CenterVertically) {
                    Icon(if (w.login) Icons.Default.Lock else Icons.Default.TouchApp, null, tint = MaterialTheme.colorScheme.primary)
                    Column(Modifier.padding(horizontal = 10.dp).weight(1f)) {
                        Text(w.requestText, fontWeight = FontWeight.Bold)
                        Text("#${Chat.active} · ${w.origin}", style = MaterialTheme.typography.bodySmall)
                    }
                    TextButton({
                        if (w.login) login = w else {
                            Live.select(w.id)
                            Live.expanded = true
                            Live.send("take", w.id)
                        }
                    }) { Text("Open") }
                    IconButton({ Live.send("deny", w.id) }, Modifier.size(36.dp)) { Icon(Icons.Default.Close, "Decline") }
                }
            }
        }
        itemsIndexed(lines, key = { _, l -> l.bubble }) { index, line ->
            val whenSent = Date(line.ts * 1000)
            val previous = lines.getOrNull(index + 1)
            val arrival = remember { MutableTransitionState(index >= inserted).apply { targetState = true } }
            val initial = remember { if (index == inserted - 1 && line.role == "user") released else 0 }
            AnimatedVisibility(arrival, enter = expandVertically(tween(225), Alignment.Top) { minOf(it, initial) } + fadeIn(tween(175))) {
                val selected = line.bubble == hit?.bubble
                val locate = if (selected) Modifier.layout { measurable, constraints ->
                    val child = measurable.measure(constraints)
                    val y = child[FirstMatch]
                    if (y != AlignmentLine.Unspecified) matchY = y
                    layout(child.width, child.height) { child.place(0, 0) }
                } else Modifier
                Column(locate.fillMaxWidth()) {
                    if (previous == null || date.format(whenSent) != date.format(Date(previous.ts * 1000))) {
                        DayLabel(date.format(whenSent), Modifier.align(Alignment.CenterHorizontally).padding(vertical = 5.dp))
                    }
                    Bubble(line, time.format(whenSent), markwon, dark, pixel, fontSize,
                        if (query.matches(line)) query.pattern else null, selected)
                }
            }
        }
        if (!searching && Chat.online && leading == 0 && lines.all { it.role == "startup" } &&
            Chat.availableCommands.any { it.name == "/connect" }) {
            item("setup") {
                Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                    FilledTonalButton({ Chat.send("/connect") }) { Text("Set up AI provider · /connect") }
                }
            }
        }
    }
    SessionPullIndicator(pull, Modifier.align(Alignment.BottomCenter).padding(bottom = footer + 12.dp))
    if (searching) SearchControls(query, { query = it }, position, hits.size,
        { delta -> target = hits[(position + delta).mod(hits.size)].bubble },
        { searchHeight = it }, closeSearch)
    else if (!following && !atEnd) ScrollingDate(scroll, header, lines, date)
    AnimatedVisibility(!searching && !atEnd && !following, Modifier.align(Alignment.BottomEnd).padding(end = 8.dp, bottom = footer),
        enter = fadeIn() + scaleIn(), exit = fadeOut() + scaleOut()) {
        SmallFloatingActionButton({ scope.launch { scroll.animateScrollToItem(0); following = true } },
            shape = CircleShape) { Icon(Icons.Default.KeyboardArrowDown, "Scroll to bottom") }
    }
    login?.let { w ->
        if (requests.any { it.id == w.id && it.origin == w.origin }) LoginDialog(w) { login = null }
        else LaunchedEffect(w) { login = null }
    }
}

@Composable
fun Conversation(forget: () -> Unit) {
    val context = LocalContext.current
    val prefs = remember { context.getSharedPreferences("appearance", 0) }
    var wallpaper by remember { mutableStateOf(prefs.getString("wall", "airfield")!!) }
    var pixel by remember { mutableStateOf(prefs.getBoolean("retro", false)) }
    var size by remember { mutableFloatStateOf(prefs.getFloat("size", 16f)) }
    var dialog by remember { mutableStateOf("") }
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) {
            runCatching { context.contentResolver.takePersistableUriPermission(uri, android.content.Intent.FLAG_GRANT_READ_URI_PERMISSION) }
            wallpaper = uri.toString()
        }
    }
    LaunchedEffect(wallpaper, pixel, size) {
        prefs.edit { putString("wall", wallpaper); putBoolean("retro", pixel); putFloat("size", size) }
    }
    val dark = isSystemInDarkTheme()
    val chrome = if (dark) Color(0xf3183041) else Color(0xfafff7e6)
    val ink = if (dark) Color(0xfffff8e9) else Color(0xff152b39)
    val fontSize = (size + if (pixel) 5 else 0).sp
    val density = LocalDensity.current
    val top = WindowInsets.statusBars.asPaddingValues().calculateTopPadding()
    val bottom = WindowInsets.navigationBars.exclude(WindowInsets.ime).asPaddingValues().calculateBottomPadding()
    var composer by remember { mutableStateOf(47.dp) }
    var compact by remember(density, fontSize, pixel) { mutableStateOf(47.dp) }
    var beforeSend by remember { mutableStateOf<String?>(null) }
    val wide = LocalWindowInfo.current.containerSize.width >= with(density) { 650.dp.roundToPx() }
    val focus = remember { FocusRequester() }
    var focused by remember { mutableStateOf(false) }
    val keyboard = LocalSoftwareKeyboardController.current
    val header = top + 76.dp
    val searching = dialog == "search"
    // Keep multiline space until the echo arrives. A busy worker can queue the
    // prompt for much longer, so release the editor shortly after the receipt.
    val sending = beforeSend != null && Chat.input.isEmpty()
    val waiting = sending && beforeSend == Chat.timeline.lastOrNull()?.bubble.orEmpty()
    LaunchedEffect(beforeSend, Chat.pending, waiting) {
        if (beforeSend != null && !Chat.pending) {
            delay(300)
            beforeSend = null
        }
    }
    val footer = when {
        searching -> 48.dp
        sending && !waiting -> compact
        else -> composer
    } + bottom + 12.dp
    val sessions = {
        Chat.socket?.send("/sessions")
        dialog = "sessions"
    }
    fun choose(item: Slash, inline: Boolean) {
        dialog = ""
        when {
            item.name == "/sessions" -> {
                if (inline) Chat.input = ""
                sessions()
            }
            item.usage.startsWith("<") || item.skill || (inline && item.usage.isNotEmpty()) -> {
                Chat.input = item.name + " "
                focus.requestFocus()
                keyboard?.show()
            }
            else -> Chat.send(item.name, fromInput = inline)
        }
    }
    Row(Modifier.fillMaxSize()) {
        if (wide) {
            Surface(Modifier.fillMaxHeight().fillMaxWidth(.31f), tonalElevation = 3.dp) {
                Column(Modifier.safeDrawingPadding().padding(8.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text("Sessions", Modifier.weight(1f).padding(start = 10.dp), style = MaterialTheme.typography.titleLarge)
                        IconButton({ Chat.socket?.send("/sessions") }, enabled = Chat.online) { Icon(Icons.Default.Refresh, "Refresh") }
                    }
                    FilledTonalButton({ Chat.send("/new") }, Modifier.fillMaxWidth(), enabled = Chat.online) {
                        Text("+ New session")
                    }
                    SessionList(Modifier.weight(1f)) {}
                }
            }
        }
        Box(Modifier.weight(1f).fillMaxHeight()) {
            Wallpaper(wallpaper, dark)
            WithPanelPages {
                Box(Modifier.fillMaxSize().imePadding().windowInsetsPadding(WindowInsets.displayCutout.only(WindowInsetsSides.Horizontal))) {
                    Timeline(top, footer, dark, pixel, fontSize, searching, allowPull = dialog.isEmpty()) { dialog = "" }
                    if (!searching) {
                        PilotHeader(chrome, ink, sessions, { dialog = it }, forget)
                        PromptBar(Modifier.align(Alignment.BottomCenter).navigationBarsPadding().padding(6.dp)
                            .onSizeChanged {
                                composer = with(density) { it.height.toDp() }
                                if (Chat.input.isEmpty() && !Chat.pending && !sending) compact = composer
                            },
                            if (waiting || Chat.pending) composer else 0.dp, chrome, ink, pixel, fontSize,
                            focus, { focused = it }, { dialog = "commands" }) {
                            if (Chat.input.trim() == "/sessions") { sessions(); Chat.input = "" }
                            else {
                                if (composer > compact + 1.dp) beforeSend = Chat.timeline.lastOrNull()?.bubble.orEmpty()
                                Chat.send(Chat.input, fromInput = true)
                            }
                        }
                        PanelWindows(header, footer)
                        BrowserOverlay(header, footer)
                        if (focused && dialog.isEmpty()) CommandSuggestions(
                            Modifier.align(Alignment.BottomCenter).padding(start = 8.dp, end = 8.dp,
                                top = header, bottom = footer + 2.dp)) { choose(it, true) }
                    }
                }
            }
        }
    }
    VaultDialog()
    if (Chat.notice.isNotBlank() && !Vault.open) AlertDialog(
        onDismissRequest = { Chat.notice = "" }, properties = secureDialog, title = { Text("pi.lot") },
        text = { androidx.compose.foundation.text.selection.SelectionContainer { Text(Chat.notice) } },
        confirmButton = { TextButton({ Chat.notice = "" }) { Text("OK") } })
    if (dialog == "cronjobs") CronjobsDialog { dialog = "" }
    if (dialog == "google") GoogleAccountDialog { dialog = "" }
    if (dialog == "alerts") AlertsDialog { dialog = "" }
    if (dialog == "commands") CommandMenu({ dialog = "" }) { choose(it, false) }
    if (dialog == "style") AlertDialog(onDismissRequest = { dialog = "" }, title = { Text("Appearance") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                PilotAnimation(2, Modifier.size(116.dp).align(Alignment.CenterHorizontally))
                Text("Hello, pilot! 01:23", fontFamily = if (pixel) retro else FontFamily.Default, fontSize = fontSize)
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("Retro · VT323", Modifier.weight(1f))
                    Switch(pixel, { pixel = it })
                }
                Text("Font size · ${size.toInt()}")
                Slider(size, { size = it }, valueRange = 13f..22f, steps = 8)
                Text("Background", fontWeight = FontWeight.Bold)
                TextButton({ wallpaper = "airfield" }) { Text("Airfield · Default") }
                TextButton({ wallpaper = "plain" }) { Text("Solid color") }
                TextButton({ pick.launch(arrayOf("image/*")) }) { Text("Choose your own image") }
            }
        }, confirmButton = { TextButton({ dialog = "" }) { Text("Done") } })
    if (dialog == "sessions") AlertDialog(onDismissRequest = { dialog = "" }, title = { Text("Sessions") },
        text = { SessionList(Modifier.fillMaxWidth()) { dialog = "" } },
        confirmButton = { TextButton({ Chat.send("/new"); dialog = "" }, enabled = Chat.online) { Text("New session") } })
}
