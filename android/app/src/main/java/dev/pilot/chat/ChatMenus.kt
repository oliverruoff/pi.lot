package dev.pilot.chat

import android.content.Intent
import android.provider.Settings
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.*
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.content.edit
import kotlinx.coroutines.delay
import org.json.JSONObject

internal fun matchingCommands(input: String, commands: List<Slash>): List<Slash> {
    if (!input.startsWith('/') || input.any { it.isWhitespace() }) return emptyList()
    return commands.filter { it.name.startsWith(input, true) || it.alias.startsWith(input, true) }
        .sortedByDescending { it.name.equals(input, true) || it.alias.equals(input, true) }
}

@Composable
private fun CommandRow(c: Slash, compact: Boolean, choose: (Slash) -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(enabled = Chat.online && !Chat.pending) { choose(c) }
        .padding(horizontal = 16.dp, vertical = if (compact) 7.dp else 12.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(c.name, color = MaterialTheme.colorScheme.primary, fontWeight = FontWeight.Bold,
                    maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (c.alias.isNotEmpty()) Text("  ${c.alias}")
                if (c.usage.isNotEmpty()) Text("  ${c.usage}", style = MaterialTheme.typography.bodySmall,
                    maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            if (c.description.isNotBlank()) Text(c.description, maxLines = if (compact) 1 else 2,
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                overflow = TextOverflow.Ellipsis)
        }
        Icon(if (c.skill) Icons.Default.AutoAwesome else Icons.Default.ChevronRight, null, Modifier.size(20.dp))
    }
}

@Composable
fun CommandSuggestions(modifier: Modifier, choose: (Slash) -> Unit) {
    val input = Chat.input
    if (!Chat.online || Chat.pending || !input.startsWith('/') || input.any { it.isWhitespace() }) return
    LaunchedEffect(Unit) { Live.send("commands", "") }
    val matches = matchingCommands(input, Chat.availableCommands)
    if (matches.isEmpty()) return
    Surface(modifier.testTag("suggestions"), shape = MaterialTheme.shapes.large,
        tonalElevation = 3.dp, shadowElevation = 4.dp) {
        LazyColumn(Modifier.fillMaxWidth().heightIn(max = 228.dp), contentPadding = PaddingValues(vertical = 4.dp),
            state = key(input) { rememberLazyListState() }) {
            items(matches, key = { it.name }) { CommandRow(it, true, choose) }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun CommandMenu(close: () -> Unit, choose: (Slash) -> Unit) {
    var query by remember { mutableStateOf("") }
    val commands = Chat.availableCommands.filter {
        "${it.name} ${it.alias} ${it.description}".contains(query.trim(), true)
    }
    LaunchedEffect(Unit) { Live.send("commands", "") }
    ModalBottomSheet(onDismissRequest = close, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().fillMaxHeight(.82f).imePadding().padding(horizontal = 16.dp)) {
            Text("Befehle & Skills", style = MaterialTheme.typography.headlineSmall)
            OutlinedTextField(query, { query = it }, Modifier.fillMaxWidth().padding(vertical = 10.dp),
                leadingIcon = { Icon(Icons.Default.Search, null) }, singleLine = true,
                placeholder = { Text("Befehle durchsuchen") }, shape = MaterialTheme.shapes.extraLarge)
            LazyColumn {
                items(commands, key = { it.name }) { CommandRow(it, false, choose) }
                if (commands.isEmpty()) item {
                    Text("Du kannst jeden /Befehl direkt eingeben.", Modifier.padding(vertical = 20.dp))
                }
            }
        }
    }
}

@Composable
fun QuestionCard(item: Question) {
    var typed by remember(item.id) { mutableStateOf("") }
    var entering by remember(item.id) { mutableStateOf(false) }
    fun answer(value: String) {
        Live.send("answer", item.id, "session" to item.session, "answer" to value)
        typed = ""
        entering = false
    }
    Surface(shape = MaterialTheme.shapes.large, tonalElevation = 4.dp) {
        Column(Modifier.padding(14.dp)) {
            Text("#${item.session}", style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.primary)
            Text(item.title, style = MaterialTheme.typography.titleMedium)
            if (item.message.isNotBlank()) Text(item.message)
            val options = if (item.method == "confirm") listOf("Ja", "Nein") else item.options
            Column(Modifier.heightIn(max = 260.dp).verticalScroll(rememberScrollState())) {
                options.forEachIndexed { index, label ->
                    FilledTonalButton({
                        answer(if (item.method == "confirm") (if (index == 0) "yes" else "no") else "${index + 1}")
                    }, Modifier.fillMaxWidth()) { Text(label) }
                }
            }
            Row {
                if (item.method != "confirm") TextButton({ entering = true }) { Text("Antwort eingeben") }
                TextButton({ answer("/cancel") }) { Text("Abbrechen") }
            }
        }
    }
    if (entering) AlertDialog(onDismissRequest = { entering = false; typed = "" }, properties = secureDialog,
        title = { Text(item.title) },
        text = {
            OutlinedTextField(typed, { typed = it }, singleLine = item.secure,
                keyboardOptions = if (item.secure) KeyboardOptions(keyboardType = KeyboardType.Password) else KeyboardOptions.Default,
                visualTransformation = if (item.secure) PasswordVisualTransformation() else VisualTransformation.None)
        }, confirmButton = { TextButton({ answer(typed) }) { Text("Senden") } })
}

@Composable
fun AlertsDialog(close: () -> Unit) {
    val context = LocalContext.current
    val prefs = remember { context.getSharedPreferences("appearance", 0) }
    var instant by remember { mutableStateOf(prefs.getBoolean("instant", false)) }
    fun channel(id: String) {
        context.startActivity(Intent(Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS)
            .putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName).putExtra(Settings.EXTRA_CHANNEL_ID, id))
    }
    AlertDialog(onDismissRequest = close, title = { Text("Benachrichtigungen") }, text = {
        Column(Modifier.verticalScroll(rememberScrollState())) {
            if (Chat.online && Chat.availableCommands.any { it.name == "/toggle" }) {
                val target = if (Chat.appAlertsAfter < 0) "Telegram" else "pi.lot App"
                Text("Aktiv: $target · Wechsel mit /toggle", color = MaterialTheme.colorScheme.primary)
                Spacer(Modifier.height(12.dp))
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("Direktempfang im Hintergrund", Modifier.weight(1f), fontWeight = FontWeight.SemiBold)
                Switch(instant, {
                    instant = it
                    prefs.edit { putBoolean("instant", it) }
                })
            }
            Text(if (instant) "Android zeigt beim Direktempfang eine Dienstmeldung an. Du kannst diesen Kanal getrennt von den Chatnachrichten stummschalten."
                else "Keine dauerhafte Statusmeldung. Wenn Android die Verbindung pausiert, ruft die App Nachrichten regelmäßig nach. Das kann 15 Minuten oder länger dauern.")
            if (instant) TextButton({ channel("connection") }) { Text("Statuskanal in Android öffnen") }
            TextButton({ channel("chat") }) { Text("Chatnachrichten in Android öffnen") }
        }
    }, confirmButton = { TextButton(close) { Text("Fertig") } })
}

@Composable
fun CronjobsDialog(close: () -> Unit) {
    var failed by remember(Chat.online) { mutableStateOf(false) }
    LaunchedEffect(Chat.online) {
        if (Chat.transmit(JSONObject().put("op", "cronjobs"))) delay(10_000)
        failed = Chat.cronjobs == null
    }
    val jobs = Chat.cronjobs?.optJSONArray("cronjobs")
    AlertDialog(onDismissRequest = close, properties = secureDialog, title = { Text("Cronjobs") },
        text = {
            when {
                Chat.cronjobs == null && !failed -> Text("Cronjobs werden geladen …")
                jobs == null -> Text("Cronjobs konnten nicht geladen werden.")
                jobs.length() == 0 -> Text("Keine Cronjobs vorhanden.")
                else -> LazyColumn(Modifier.fillMaxWidth()) {
                    items(jobs.length()) { index ->
                        val job = jobs.getJSONObject(index)
                        if (index > 0) HorizontalDivider(Modifier.padding(vertical = 12.dp))
                        Text(job.getString("name"), fontWeight = FontWeight.Bold)
                        val state = if (job.optBoolean("enabled", true)) "Aktiv" else "Deaktiviert"
                        Text("$state · ${job.getString("schedule")}", color = MaterialTheme.colorScheme.primary)
                        Text(job.getString("prompt"), Modifier.padding(top = 4.dp))
                    }
                }
            }
        },
        confirmButton = { TextButton(close) { Text("Schließen") } })
}
