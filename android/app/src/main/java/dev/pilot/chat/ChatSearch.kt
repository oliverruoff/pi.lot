package dev.pilot.chat

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.layout.AlignmentLine
import androidx.compose.ui.layout.HorizontalAlignmentLine
import androidx.compose.ui.layout.layout
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.*
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*

internal data class ChatQuery(val text: String = "", val matchCase: Boolean = false, val words: Boolean = false) {
    val pattern: Regex? = text.takeUnless { it.isBlank() }?.let {
        val literal = Regex.escape(it)
        val word = """[\p{L}\p{M}\p{N}_]"""
        Regex(if (words) "(?<!$word)$literal(?!$word)" else literal,
            if (matchCase) emptySet() else setOf(RegexOption.IGNORE_CASE))
    }

    fun matches(line: Line): Boolean = pattern != null &&
        (pattern.containsMatchIn(line.text) || pattern.containsMatchIn(line.detail))
}

internal val highlight = Color(0xffffd66b)
internal val highlightInk = Color(0xff172c38)

private fun Regex?.marked(text: String): AnnotatedString {
    if (this == null) return AnnotatedString(text)
    return buildAnnotatedString {
        append(text)
        for (match in findAll(text)) {
            addStyle(SpanStyle(color = highlightInk, background = highlight), match.range.first, match.range.last + 1)
        }
    }
}

// Compose propagates this coordinate through padding, quotes and Markdown blocks
// so the timeline can reveal the actual matching line in a very tall message.
internal val FirstMatch = HorizontalAlignmentLine(::minOf)

internal fun Modifier.matchLine(y: () -> Int) = layout { measurable, constraints ->
    val child = measurable.measure(constraints)
    val offset = y()
    val lines = if (offset == AlignmentLine.Unspecified) emptyMap() else mapOf<AlignmentLine, Int>(FirstMatch to offset)
    layout(child.width, child.height, lines) { child.place(0, 0) }
}

@Composable
internal fun SearchText(text: String, search: Regex?, modifier: Modifier = Modifier,
                        color: Color = Color.Unspecified, style: TextStyle = LocalTextStyle.current,
                        maxLines: Int = Int.MAX_VALUE, overflow: TextOverflow = TextOverflow.Clip) {
    val marked = remember(text, search) { search.marked(text) }
    val match = marked.spanStyles.firstOrNull()?.start
    var y by remember(marked) { mutableIntStateOf(AlignmentLine.Unspecified) }
    Text(marked, if (match == null) modifier else modifier.matchLine { y },
        color = color, style = style, maxLines = maxLines, overflow = overflow,
        onTextLayout = { if (match != null) y = it.getBoundingBox(match).center.y.toInt() })
}

@Composable
private fun Option(label: String, checked: Boolean, change: (Boolean) -> Unit) {
    Row(Modifier.toggleable(checked, role = Role.Checkbox, onValueChange = change).padding(end = 8.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Checkbox(checked, null, Modifier.size(36.dp))
        Text(label, style = MaterialTheme.typography.labelMedium)
    }
}

@Composable
internal fun BoxScope.SearchControls(
    query: ChatQuery, update: (ChatQuery) -> Unit, position: Int, count: Int, step: (Int) -> Unit,
    headerHeight: (Dp) -> Unit, close: () -> Unit
) {
    val focus = remember { FocusRequester() }
    val keyboard = LocalSoftwareKeyboardController.current
    val density = LocalDensity.current
    BackHandler(onBack = close)
    LaunchedEffect(Unit) { focus.requestFocus() }
    Surface(Modifier.align(Alignment.TopCenter).statusBarsPadding().padding(6.dp)
        .onSizeChanged { headerHeight(with(density) { it.height.toDp() }) },
        shape = MaterialTheme.shapes.extraLarge, tonalElevation = 3.dp, shadowElevation = 3.dp) {
        Column(Modifier.fillMaxWidth().padding(bottom = 5.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                IconButton(close) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Suche schließen") }
                BasicTextField(query.text, { update(query.copy(text = it)) },
                    Modifier.weight(1f).testTag("search").focusRequester(focus).padding(vertical = 10.dp),
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(autoCorrectEnabled = false, imeAction = ImeAction.Search),
                    keyboardActions = KeyboardActions(onSearch = { keyboard?.hide() }),
                    textStyle = MaterialTheme.typography.bodyLarge.copy(color = LocalContentColor.current),
                    cursorBrush = SolidColor(MaterialTheme.colorScheme.primary),
                    decorationBox = { field ->
                        if (query.text.isEmpty()) Text("Im Chat suchen", color = LocalContentColor.current.copy(.6f))
                        field()
                    })
                if (query.text.isNotEmpty()) IconButton({
                    update(query.copy(text = ""))
                    focus.requestFocus()
                    keyboard?.show()
                }) { Icon(Icons.Default.Close, "Suchtext löschen") }
            }
            FlowRow(Modifier.fillMaxWidth().padding(horizontal = 8.dp), horizontalArrangement = Arrangement.SpaceEvenly) {
                Option("Groß-/Kleinschreibung", query.matchCase) { update(query.copy(matchCase = it)) }
                Option("Ganze Wörter", query.words) { update(query.copy(words = it)) }
            }
        }
    }
    Surface(Modifier.align(Alignment.BottomCenter).navigationBarsPadding().padding(6.dp),
        shape = CircleShape, tonalElevation = 3.dp, shadowElevation = 3.dp) {
        Row(Modifier.padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton({ step(1) }, enabled = count > 1) {
                Icon(Icons.Default.KeyboardArrowUp, "Älterer Treffer")
            }
            Text(when {
                query.pattern == null -> "Chat durchsuchen"
                count == 0 -> "Keine Treffer"
                else -> "${position + 1} von $count"
            }, Modifier.padding(horizontal = 10.dp), style = MaterialTheme.typography.labelLarge)
            IconButton({ step(-1) }, enabled = count > 1) {
                Icon(Icons.Default.KeyboardArrowDown, "Neuerer Treffer")
            }
        }
    }
}
