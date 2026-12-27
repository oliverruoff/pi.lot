package dev.pilot.chat

import android.annotation.SuppressLint
import android.content.Context
import android.view.ViewGroup
import android.webkit.*
import android.widget.FrameLayout
import androidx.compose.foundation.*
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.*
import androidx.core.text.htmlEncode
import io.noties.markwon.Markwon
import io.noties.markwon.AbstractMarkwonPlugin
import io.noties.markwon.LinkResolverDef
import io.noties.markwon.MarkwonConfiguration
import io.noties.markwon.ext.strikethrough.StrikethroughPlugin
import io.noties.markwon.ext.tables.TablePlugin
import io.noties.markwon.html.HtmlPlugin
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayInputStream
import kotlin.math.roundToInt

data class Panel(val id: String, val title: String, val html: Boolean, val content: String, val message: Long)

object Panels {
    var views by mutableStateOf(listOf<Panel>())
    var selected by mutableStateOf("")
    var full by mutableStateOf("")
    var minimized by mutableStateOf(false)

    fun clear() {
        views = emptyList()
        selected = ""
        full = ""
        minimized = false
        Vault.proposals = emptyList()
    }

    fun update(data: JSONObject) {
        if (data.getInt("viewSession") != Chat.active) return
        val previous = views
        val rows = data.getJSONArray("views")
        views = List(rows.length()) { i ->
            val v = rows.getJSONObject(i)
            Panel(v.getString("id"), v.getString("title"), v.getString("format") == "html",
                v.getString("content"), v.optLong("message"))
        }
        val windows = views.filter { it.message == 0L }
        val fresh = windows.lastOrNull { v -> previous.none { it.id == v.id } }
        if (fresh != null || windows.none { it.id == selected }) {
            selected = (fresh ?: windows.lastOrNull())?.id.orEmpty()
            minimized = false
        }
        if (views.none { it.id == full }) full = ""
        Vault.proposals = Vault.entries(data.optJSONArray("proposals") ?: JSONArray())
    }

    fun close(panel: Panel) {
        Chat.transmit(JSONObject().put("op", "closeView").put("id", panel.id))
    }
}

fun markdownRenderer(context: Context): Markwon = Markwon.builder(context)
    .usePlugin(HtmlPlugin.create())
    .usePlugin(StrikethroughPlugin.create())
    .usePlugin(TablePlugin.create(context))
    .usePlugin(object : AbstractMarkwonPlugin() {
        override fun configureConfiguration(builder: MarkwonConfiguration.Builder) {
            val resolver = LinkResolverDef()
            builder.linkResolver { view, url ->
                if (url.toHttpUrlOrNull() != null) resolver.resolve(view, url)
            }
        }
    })
    .build()

/** Untrusted documents have no host bridge, file access, network or parent origin. */
@SuppressLint("SetJavaScriptEnabled")
internal fun sandbox(context: Context, content: String): WebView {
    val policy = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; " +
        "img-src data:; font-src data:; connect-src 'none'; frame-src about:; form-action 'none'; base-uri 'none'"
    val doc = """<!doctype html><meta http-equiv="Content-Security-Policy" content="$policy">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <style>body{margin:0;color:#142738;font:16px system-ui}iframe{width:100%;height:100%;border:0;position:fixed;inset:0}</style>
        <iframe sandbox="allow-scripts" referrerpolicy="no-referrer" srcdoc="${content.htmlEncode()}"></iframe>"""
    return WebView(context).apply {
        settings.apply {
            allowFileAccess = false
            allowContentAccess = false
            blockNetworkLoads = true
            domStorageEnabled = false
            cacheMode = WebSettings.LOAD_NO_CACHE
            javaScriptCanOpenWindowsAutomatically = false
            javaScriptEnabled = true
        }
        importantForAutofill = android.view.View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
        webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) = true
            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
                if (request.url.scheme in setOf("about", "data")) return null
                return WebResourceResponse("text/plain", "utf-8", ByteArrayInputStream(byteArrayOf()))
            }
        }
        loadDataWithBaseURL(null, doc, "text/html", "utf-8", null)
    }
}

// A document can move from a bubble into a dialog or be hidden by a session
// switch. Keep its JS state in the original WebView for the life of this screen.
private class PanelPages(private val context: Context) {
    private val pages = linkedMapOf<String, WebView>()

    fun attach(host: FrameLayout, panel: Panel) {
        val view = pages.remove(panel.id) ?: sandbox(context, panel.content)
        pages[panel.id] = view
        (view.parent as? ViewGroup)?.removeView(view)
        host.addView(view)
        view.onResume()
    }

    fun detach(host: FrameLayout, panel: Panel, session: Int) {
        val view = host.getChildAt(0) as? WebView ?: return
        host.removeView(view)
        view.onPause()
        if (Chat.online && session == Chat.active && Panels.views.none { it.id == panel.id }) {
            pages.remove(panel.id)?.destroy()
        }
        // Bound memory use for hidden windows and offscreen inline views.
        val idle = pages.filterValues { it.parent == null }.keys
        idle.take((idle.size - 6).coerceAtLeast(0)).forEach { pages.remove(it)?.destroy() }
    }

    fun dispose() {
        pages.values.forEach {
            (it.parent as? ViewGroup)?.removeView(it)
            it.destroy()
        }
        pages.clear()
    }
}

private val LocalPages = staticCompositionLocalOf<PanelPages> { error("Missing panel host") }

@Composable
fun WithPanelPages(content: @Composable () -> Unit) {
    val context = LocalContext.current
    val pages = remember(context) { PanelPages(context) }
    DisposableEffect(pages) { onDispose { pages.dispose() } }
    CompositionLocalProvider(LocalPages provides pages, content = content)
}

@Composable
private fun PanelBody(panel: Panel, modifier: Modifier) {
    key(panel.id) {
        if (panel.html) {
            val pages = LocalPages.current
            val session = Chat.active
            AndroidView(factory = { FrameLayout(it).apply { pages.attach(this, panel) } }, modifier = modifier,
                onRelease = { pages.detach(it, panel, session) }, update = {})
        } else {
            val ctx = LocalContext.current
            val renderer = remember(ctx) { markdownRenderer(ctx) }
            val ink = MaterialTheme.colorScheme.onSurface
            Box(modifier.verticalScroll(rememberScrollState()).padding(14.dp)) {
                MarkdownText(panel.content, renderer, ink, 16.sp, false)
            }
        }
    }
}

@Composable
private fun PanelTitle(panel: Panel, canMinimize: Boolean, full: Boolean, modifier: Modifier = Modifier) {
    Row(modifier.fillMaxWidth().padding(start = 11.dp), verticalAlignment = Alignment.CenterVertically) {
        Icon(Icons.Default.Widgets, null, Modifier.size(16.dp), tint = MaterialTheme.colorScheme.primary)
        Text(panel.title, Modifier.padding(start = 7.dp).weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis,
            style = MaterialTheme.typography.labelLarge)
        if (canMinimize) IconButton({ Panels.minimized = true }, Modifier.size(34.dp)) {
            Icon(Icons.Default.Remove, "Minimieren")
        }
        IconButton({ Panels.full = if (full) "" else panel.id }, Modifier.size(36.dp)) {
            Icon(if (full) Icons.Default.FullscreenExit else Icons.Default.Fullscreen, "Größe ändern")
        }
        IconButton({ Panels.close(panel) }, Modifier.size(36.dp)) {
            Icon(Icons.Default.Close, "Ansicht schließen")
        }
    }
}

@Composable
fun InlinePanel(panel: Panel) {
    Surface(Modifier.fillMaxWidth(), shape = RoundedCornerShape(14.dp), tonalElevation = 2.dp) {
        Column {
            PanelTitle(panel, false, false)
            if (Panels.full != panel.id) PanelBody(panel, Modifier.fillMaxWidth().height(238.dp))
        }
    }
}

@Composable
fun PanelWindows(top: Dp, bottom: Dp) {
    val views = Panels.views
    val windows = views.filter { it.message == 0L }
    views.find { it.id == Panels.full }?.let { panel ->
        Dialog({ Panels.full = "" }, properties = DialogProperties(usePlatformDefaultWidth = false)) {
            Surface(Modifier.fillMaxSize()) {
                Column(Modifier.safeDrawingPadding()) {
                    PanelTitle(panel, false, true)
                    PanelBody(panel, Modifier.fillMaxWidth().weight(1f))
                }
            }
        }
    }
    val selected = windows.find { it.id == Panels.selected } ?: return
    if (Live.expanded || selected.id == Panels.full) return
    BoxWithConstraints(Modifier.fillMaxSize().padding(top = top, bottom = bottom).padding(horizontal = 8.dp)) {
        if (Panels.minimized) {
            FilledTonalButton({ Panels.minimized = false }, Modifier.align(Alignment.BottomStart)) {
                Icon(Icons.Default.Widgets, null)
                Text(" Ansichten · ${windows.size}")
            }
            return@BoxWithConstraints
        }
        var drag by remember { mutableStateOf<Offset?>(null) }
        var dims by remember { mutableStateOf(IntSize.Zero) }
        val dx = (constraints.maxWidth - dims.width).coerceAtLeast(0).toFloat()
        val dy = (constraints.maxHeight - dims.height).coerceAtLeast(0).toFloat()
        val pos = drag ?: Offset(0f, dy)
        Surface(Modifier.offset { IntOffset(pos.x.coerceIn(0f, dx).roundToInt(), pos.y.coerceIn(0f, dy).roundToInt()) }
            .width(minOf(maxWidth * .89f, 400.dp)).height(minOf(340.dp, maxHeight * .74f))
            .onSizeChanged { dims = it }, shape = RoundedCornerShape(18.dp), shadowElevation = 12.dp, tonalElevation = 4.dp) {
            Column {
                PanelTitle(selected, true, false, Modifier.pointerInput(dx, dy) {
                    detectDragGestures { event, move ->
                        event.consume()
                        val next = (drag ?: Offset(0f, dy)) + move
                        drag = Offset(next.x.coerceIn(0f, dx), next.y.coerceIn(0f, dy))
                    }
                })
                if (windows.size > 1) Row(Modifier.horizontalScroll(rememberScrollState())) {
                    windows.forEach { v ->
                        TextButton({ Panels.selected = v.id }, enabled = selected.id != v.id) { Text(v.title.take(24)) }
                    }
                }
                PanelBody(selected, Modifier.weight(1f).fillMaxWidth())
            }
        }
    }
}
