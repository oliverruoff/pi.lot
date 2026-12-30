package dev.pilot.chat

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.graphics.Typeface
import android.text.SpannableString
import android.text.Spanned
import android.text.style.BackgroundColorSpan
import android.text.style.ForegroundColorSpan
import android.widget.TextView
import androidx.compose.animation.*
import androidx.compose.animation.core.*
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.draw.*
import androidx.compose.ui.graphics.*
import androidx.compose.ui.layout.AlignmentLine
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.*
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.FileProvider
import io.noties.markwon.Markwon
import io.noties.markwon.MarkwonVisitor
import io.noties.markwon.ext.tables.TableAwareMovementMethod
import io.noties.markwon.ext.tables.TableSpan
import io.noties.markwon.html.HtmlPlugin
import org.commonmark.ext.gfm.tables.TableBlock
import org.commonmark.node.CustomNode
import org.commonmark.node.Document
import org.commonmark.node.Node
import org.commonmark.node.Visitor
import java.net.URLConnection

private data class MarkdownPart(val content: Spanned, val columns: Int = 0, val matchedColumn: Int? = null,
                                val matchedRow: Int? = null)

private fun Node.children() = generateSequence(firstChild) { it.next }

private fun Regex.mark(text: CharSequence, span: (Any, Int, Int) -> Unit) {
    for (match in findAll(text)) {
        span(BackgroundColorSpan(highlight.toArgb()), match.range.first, match.range.last + 1)
        span(ForegroundColorSpan(highlightInk.toArgb()), match.range.first, match.range.last + 1)
    }
}

// TablePlugin removes each cell from the document before HtmlPlugin applies its spans.
private class CellEnd(private val html: HtmlPlugin, private val search: Regex?, private val found: () -> Unit) : CustomNode() {
    private var start = 0
    val begin = object : CustomNode() {
        override fun accept(visitor: Visitor) {
            if (visitor is MarkwonVisitor) start = visitor.length()
        }
    }

    override fun accept(visitor: Visitor) {
        if (visitor !is MarkwonVisitor) return
        html.afterRender(this, visitor)
        val builder = visitor.builder()
        search?.mark(builder.subSequence(start, builder.length)) { span, a, b ->
            builder.setSpan(span, start + a, start + b)
            found()
        }
    }
}

// Keep prose at the bubble width while letting each table scroll independently.
private fun Markwon.parts(text: String, search: Regex?): List<MarkdownPart> = buildList {
    val doc = parse(text)
    val tables = doc.children().filterIsInstance<TableBlock>().toList()
    for (table in tables) {
        if (doc.firstChild !== table) {
            val before = Document()
            while (doc.firstChild !== table) before.appendChild(doc.firstChild)
            add(MarkdownPart(render(before)))
        }
        table.unlink()
        val columns = table.firstChild.firstChild.children().count()
        var matchedColumn: Int? = null
        var matchedRow: Int? = null
        if ('<' in text || search != null) {
            val html = requirePlugin(HtmlPlugin::class.java)
            for ((number, row) in table.children().flatMap { it.children() }.withIndex())
                for ((column, cell) in row.children().withIndex()) {
                    val end = CellEnd(html, search) {
                        if (matchedColumn == null) { matchedColumn = column; matchedRow = number }
                    }
                    if (search != null) cell.prependChild(end.begin)
                    cell.appendChild(end)
                }
        }
        val content = render(table)
        add(MarkdownPart(content, columns, matchedColumn, matchedRow))
    }
    if (doc.firstChild != null) add(MarkdownPart(render(doc)))
    if (none { it.content.isNotEmpty() }) {
        clear()
        add(MarkdownPart(SpannableString(text)))
    }
    if (search != null) for (i in indices) {
        val part = get(i)
        if (part.columns != 0) continue
        val marked = SpannableString(part.content)
        search.mark(marked) { span, start, end -> marked.setSpan(span, start, end, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE) }
        set(i, MarkdownPart(marked))
    }
}

@Composable
fun MarkdownText(text: String, markwon: Markwon, ink: Color, fontSize: TextUnit, pixel: Boolean,
                 longPress: (() -> Unit)? = null, search: Regex? = null, tap: (() -> Unit)? = null) {
    val accent = MaterialTheme.colorScheme.primary
    val parts = remember(markwon, text, fontSize, pixel, ink, accent, search) { markwon.parts(text, search) }
    val minCell = with(LocalDensity.current) { fontSize.toDp() * (if (pixel) 4.5f else 5.75f) + 8.dp }
    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
        for ((content, columns, matchedColumn, matchedRow) in parts) {
            // Markwon measures rows as zero until the TextView has drawn at a known width.
            val width = when {
                columns > 0 -> {
                    val scroll = rememberScrollState()
                    val cellWidth = with(LocalDensity.current) { minCell.roundToPx() }
                    LaunchedEffect(search, matchedColumn, cellWidth) {
                        if (matchedColumn != null) scroll.scrollTo(cellWidth * matchedColumn)
                    }
                    Modifier.fillMaxWidth().horizontalScroll(scroll).width(minCell * columns)
                }
                content.getSpans(0, content.length, TableSpan::class.java).isNotEmpty() -> Modifier.fillMaxWidth()
                else -> Modifier
            }
            val match = remember(content, search) { search?.find(content)?.range?.first }
            // Read the current layout after each measure, including Markwon's second pass.
            var view by remember { mutableStateOf<TextView?>(null) }
            val modifier = if (match == null && matchedRow == null) width else width.matchLine {
                val layout = view?.layout ?: return@matchLine AlignmentLine.Unspecified
                val row = matchedRow ?: layout.getLineForOffset(checkNotNull(match))
                if (row >= layout.lineCount) AlignmentLine.Unspecified
                else (layout.getLineTop(row) + layout.getLineBottom(row)) / 2
            }
            AndroidView(modifier = modifier, factory = {
                TextView(it).apply {
                    view = this
                    includeFontPadding = false
                    setLineSpacing(0f, 1.07f)
                    movementMethod = TableAwareMovementMethod.create()
                }
            }, update = {
                it.typeface = if (pixel) it.resources.getFont(R.font.vt323) else Typeface.DEFAULT
                it.textSize = fontSize.value
                it.setTextColor(ink.toArgb())
                it.setLinkTextColor(accent.toArgb())
                if (it.tag !== content) { markwon.setParsedMarkdown(it, content); it.tag = content }
                // LinkMovementMethod selects the link on press and clears selection on plain text.
                if (tap != null) it.setOnClickListener { v ->
                    if ((v as TextView).selectionStart < 0) tap()
                }
                it.setOnLongClickListener { longPress?.invoke(); longPress != null }
            })
        }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
fun Bubble(line: Line, time: String, markwon: Markwon, dark: Boolean, pixel: Boolean, fontSize: TextUnit,
           search: Regex? = null, selected: Boolean = false) {
    val mine = line.role.startsWith("user")
    val live = line.role == "draft"
    val context = LocalContext.current
    val ink = when {
        line.waiting && !dark -> Color(0xff38342f)
        mine || dark -> Color(0xfffff8e9)
        else -> Color(0xff172c38)
    }
    val accent = when {
        line.waiting -> if (dark) Color(0xffe6dbcd) else Color(0xff66594a)
        mine -> Color(0xffffe7bd)
        dark -> Color(0xffffbd78)
        else -> Color(0xff93501f)
    }
    val colors = when {
        line.waiting && dark -> listOf(Color(0xff554f49), Color(0xff413e3a))
        line.waiting -> listOf(Color(0xffefeae2), Color(0xffe1dbd1))
        mine -> listOf(Color(0xffbd5620), Color(0xffa34118))
        dark -> listOf(Color(0xfa20394b), Color(0xfa1a3040))
        else -> listOf(Color(0xfffff9ed), Color(0xfffff4de))
    }
    val shape = RoundedCornerShape(18.dp, 18.dp, if (mine) 5.dp else 18.dp, if (mine) 18.dp else 5.dp)
    var actions by remember { mutableStateOf(false) }
    val show = { actions = true }
    var confirm by remember(line.session, Chat.active, Chat.online) { mutableStateOf(false) }
    val tap = {
        if (Chat.online && line.session > 0 && line.session != Chat.active &&
            (line.role == "assistant" || live || line.role == "file")) confirm = true
    }
    if (confirm) {
        val title = Chat.sessions[line.session]?.takeUnless { it.isBlank() || it == "Untitled" }
        AlertDialog(onDismissRequest = { confirm = false }, title = { Text("Session wechseln?") },
            text = { Text("Zu Session #${line.session}${title?.let { " „$it“" }.orEmpty()} wechseln?") },
            confirmButton = {
                TextButton({ confirm = false; Chat.send("/session ${line.session}") }) { Text("Wechseln") }
            },
            dismissButton = { TextButton({ confirm = false }) { Text("Abbrechen") } })
    }
    Row(Modifier.fillMaxWidth(), horizontalArrangement = if (mine) Arrangement.End else Arrangement.Start) {
        Box(Modifier.fillMaxWidth(.88f).wrapContentWidth(if (mine) Alignment.End else Alignment.Start)) {
            Column(Modifier.shadow(1.5.dp, shape).background(Brush.linearGradient(colors))
                .then(if (selected) Modifier.border(2.dp, if (mine || dark) highlight else Color(0xffb24812), shape) else Modifier)
                .combinedClickable(onClick = tap, onLongClick = show)
                .then(if (search == null) Modifier.animateContentSize(spring(dampingRatio = .92f, stiffness = 610f)) else Modifier)
                .padding(horizontal = 12.dp, vertical = 7.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(time, color = accent, fontSize = 11.sp, lineHeight = 14.sp,
                        fontWeight = FontWeight.SemiBold)
                    Spacer(Modifier.width(9.dp))
                    Text("#${line.session}", color = if (line.waiting) accent else ink.copy(.6f),
                        fontSize = 10.sp, lineHeight = 14.sp)
                    if (line.waiting) {
                        Icon(Icons.Default.Schedule, null, Modifier.padding(start = 9.dp, end = 4.dp).size(13.dp), tint = accent)
                        Text("In der Warteschlange", color = accent, fontSize = 11.sp, lineHeight = 14.sp,
                            fontWeight = FontWeight.SemiBold)
                    } else if (mine) Icon(Icons.Default.DoneAll, null, Modifier.padding(start = 4.dp).size(13.dp), tint = accent)
                    if (live) Dots(accent)
                }
                if (!live || line.text.isNotBlank()) Spacer(Modifier.height(2.dp))
                AnimatedContent(line, contentKey = { it.role }, transitionSpec = {
                    (fadeIn(tween(190, 60)) + slideInVertically { 14 })
                        .togetherWith(fadeOut(tween(120)) + slideOutVertically { -12 })
                        .using(SizeTransform(clip = true) { _, _ -> tween(240) })
                }, label = "Neue Antwort") { item ->
                    when {
                        item.role == "panel" -> Panels.views.find { it.message == item.id }?.let { InlinePanel(it) }
                        item.role.endsWith("file") -> CompositionLocalProvider(LocalContentColor provides ink) {
                            Attachment(item, show, search)
                        }
                        item.role == "draft" || mine || item.role == "notice" -> {
                            Column {
                                if (item.role == "useranswer" && item.detail.isNotBlank()) {
                                    SearchText(item.detail, search, Modifier.padding(vertical = 3.dp)
                                        .background(Color.Black.copy(.14f), RoundedCornerShape(8.dp))
                                        .padding(horizontal = 8.dp, vertical = 5.dp),
                                        style = MaterialTheme.typography.bodySmall, color = accent)
                                }
                                if (item.text.isNotBlank()) SearchText(item.text, search,
                                    color = ink.copy(alpha = if (item.phase == "thinking") .84f else 1f),
                                    style = LocalTextStyle.current.copy(fontFamily = if (pixel) retro else FontFamily.Default,
                                        fontSize = fontSize, lineHeight = fontSize * 1.19f))
                            }
                        }
                        else -> MarkdownText(item.text, markwon, ink, fontSize, pixel, show, search, tap)
                    }
                }
            }
            DropdownMenu(expanded = actions, onDismissRequest = { actions = false }) {
                DropdownMenuItem({ Text("Kopieren") }, {
                    context.getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("pi.lot", line.text))
                    actions = false
                }, leadingIcon = { Icon(Icons.Default.ContentCopy, null) })
                DropdownMenuItem({ Text("Teilen …") }, {
                    val file = Attachments.available[line.id]?.takeIf { it.isFile }
                    val intent = Intent(Intent.ACTION_SEND)
                    if (file != null) {
                        val uri = FileProvider.getUriForFile(context, "${context.packageName}.attachments", file, line.text)
                        intent.type = URLConnection.guessContentTypeFromName(line.text) ?: "application/octet-stream"
                        intent.clipData = ClipData.newRawUri(line.text, uri)
                        intent.putExtra(Intent.EXTRA_STREAM, uri).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                    } else {
                        intent.type = "text/plain"
                        intent.putExtra(Intent.EXTRA_TEXT, line.text)
                    }
                    context.startActivity(Intent.createChooser(intent, "Weiterleiten"))
                    actions = false
                }, leadingIcon = { Icon(Icons.Default.Share, null) })
            }
        }
    }
}

@Composable
private fun Dots(color: Color) {
    val transition = rememberInfiniteTransition(label = "Antwort")
    Row(Modifier.padding(start = 6.dp)) {
        repeat(3) { n ->
            val y by transition.animateFloat(0f, -3f, infiniteRepeatable(tween(345), RepeatMode.Reverse,
                StartOffset(110 * n)), label = "Punkt")
            Box(Modifier.padding(start = 3.dp).offset { IntOffset(0, y.dp.roundToPx()) }.size(4.dp).background(color, CircleShape))
        }
    }
}
