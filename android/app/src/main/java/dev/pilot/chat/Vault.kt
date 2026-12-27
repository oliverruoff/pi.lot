package dev.pilot.chat

import android.app.Activity
import android.app.KeyguardManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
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
import androidx.compose.ui.text.input.*
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.*
import kotlinx.coroutines.delay
import org.json.*

data class Account(val id: String, val origin: String, val user: String)

object Vault {
    var accounts by mutableStateOf(listOf<Account>())
    var proposals by mutableStateOf(listOf<Account>())
    var open by mutableStateOf(false)
    var reveal by mutableStateOf("")
    var password by mutableStateOf("")
    var editing by mutableStateOf<Account?>(null)

    fun entries(items: JSONArray) = List(items.length()) {
        val item = items.getJSONObject(it)
        Account(item.getString("id"), item.getString("origin"), item.getString("user"))
    }

    fun lock() {
        open = false
        accounts = emptyList()
        editing = null
        hide()
    }

    fun hide() {
        reveal = ""
        password = ""
    }

    fun clear() { lock(); proposals = emptyList() }

    fun receive(data: JSONObject) {
        if (!open || !Chat.visible) return
        data.optJSONArray("vaultEntries")?.let {
            accounts = entries(it)
            editing = null
            hide()
        }
        data.optJSONObject("vaultSecret")?.let {
            if (it.getString("id") == reveal) password = it.getString("password")
        }
    }
}

val secureDialog = DialogProperties(securePolicy = SecureFlagPolicy.SecureOn)

@Suppress("DEPRECATION")
@Composable
fun rememberOpenVault(): () -> Unit {
    val context = LocalContext.current
    val confirm = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        if (it.resultCode == Activity.RESULT_OK && Chat.online) {
            Vault.open = true
            Chat.transmit(JSONObject().put("op", "vaultList"))
        }
    }
    return {
        val prompt = context.getSystemService(KeyguardManager::class.java)
            .createConfirmDeviceCredentialIntent("pi.lot Tresor", "Bestätige die Geräteentsperrung")
        if (prompt != null) confirm.launch(prompt)
        else Chat.notice = "Richte zunächst eine sichere Gerätesperre ein."
    }
}

@Composable
fun VaultDialog() {
    if (!Vault.open) return
    var search by remember { mutableStateOf("") }
    var deleting by remember { mutableStateOf<Account?>(null) }
    LaunchedEffect(Vault.password) { if (Vault.password.isNotEmpty()) { delay(15000); Vault.hide() } }
    LaunchedEffect(Unit) { delay(120000); Vault.lock() }
    Dialog(Vault::lock, properties = DialogProperties(usePlatformDefaultWidth = false, securePolicy = SecureFlagPolicy.SecureOn)) {
        Surface(Modifier.fillMaxSize()) {
            Column(Modifier.safeDrawingPadding().padding(16.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Default.Lock, null)
                    Text(" Tresor", Modifier.weight(1f), style = MaterialTheme.typography.titleLarge)
                    IconButton({ Vault.editing = Account("", "", "") }) { Icon(Icons.Default.Add, "Neuer Zugang") }
                    IconButton(Vault::lock) { Icon(Icons.Default.Close, "Sperren") }
                }
                OutlinedTextField(search, { search = it; Vault.hide() }, Modifier.fillMaxWidth(),
                    label = { Text("Website oder Benutzername") }, singleLine = true)
                Text("Gespeichert auf deinem pi.lot-Server · Automatische Sperre nach 2 Minuten",
                    Modifier.padding(vertical = 12.dp), style = MaterialTheme.typography.bodySmall)
                LazyColumn {
                    items(Vault.accounts.filter { "${it.origin} ${it.user}".contains(search, true) }, key = { it.id }) { a ->
                        ListItem(headlineContent = { Text(a.origin) }, supportingContent = {
                            Column {
                                Text(a.user)
                                if (Vault.reveal == a.id) Text(Vault.password)
                            }
                        }, trailingContent = {
                            Row {
                                IconButton({
                                    val visible = Vault.reveal == a.id
                                    Vault.hide()
                                    if (!visible) {
                                        Vault.reveal = a.id
                                        Live.send("vaultReveal", a.id, "origin" to a.origin)
                                    }
                                }, Modifier.size(38.dp)) { Icon(Icons.Default.Visibility, "Passwort anzeigen") }
                                IconButton({ Vault.hide(); Vault.editing = a }, Modifier.size(38.dp)) {
                                    Icon(Icons.Default.Edit, "Ändern")
                                }
                                IconButton({ deleting = a }, Modifier.size(38.dp)) { Icon(Icons.Default.Delete, "Löschen") }
                            }
                        })
                    }
                }
            }
        }
        deleting?.let { a ->
            AlertDialog(onDismissRequest = { deleting = null }, properties = secureDialog,
                title = { Text("Zugang löschen?") }, text = { Text("${a.origin}\n${a.user}") },
                confirmButton = { TextButton({ Live.send("vaultDelete", a.id); deleting = null }) { Text("Löschen") } },
                dismissButton = { TextButton({ deleting = null }) { Text("Abbrechen") } })
        }
        Vault.editing?.let { a ->
            var origin by remember(a) { mutableStateOf(a.origin) }
            var user by remember(a) { mutableStateOf(a.user) }
            var pw by remember(a) { mutableStateOf("") }
            AlertDialog(onDismissRequest = { Vault.editing = null }, properties = secureDialog,
                title = { Text(if (a.id.isEmpty()) "Neuer Zugang" else "Zugang ändern") },
                text = {
                    Column {
                        OutlinedTextField(origin, { origin = it.trim() }, label = { Text("https://example.org") },
                            singleLine = true, readOnly = a.id.isNotEmpty())
                        OutlinedTextField(user, { user = it }, label = { Text("Benutzername") }, singleLine = true)
                        PasswordField(pw) { pw = it }
                        if (Chat.notice.isNotEmpty()) Text(Chat.notice)
                    }
                }, confirmButton = {
                    TextButton({ Live.send("vaultSave", a.id, "origin" to origin, "user" to user, "password" to pw) },
                        enabled = pw.isNotBlank() && origin.startsWith("https://")) { Text("Speichern") }
                }, dismissButton = { TextButton({ Vault.editing = null }) { Text("Abbrechen") } })
        }
    }
}

@Composable
fun PasswordField(value: String, change: (String) -> Unit) {
    OutlinedTextField(value, change, label = { Text("Passwort") }, singleLine = true,
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
        visualTransformation = PasswordVisualTransformation())
}

@Composable
fun VaultProposal(a: Account) {
    Surface(shape = MaterialTheme.shapes.large, tonalElevation = 4.dp) {
        Column(Modifier.padding(16.dp)) {
            Text("Zugang speichern oder ersetzen?", style = MaterialTheme.typography.titleMedium)
            Text("${a.origin}\n${a.user}")
            Text("Nur bestätigen, wenn du pi.lot diese Daten selbst gegeben hast.", style = MaterialTheme.typography.bodySmall)
            Row {
                TextButton({ Live.send("approveVault", a.id, "allow" to false) }) { Text("Ablehnen") }
                Button({ Live.send("approveVault", a.id, "allow" to true) }) { Text("Speichern") }
            }
        }
    }
}
