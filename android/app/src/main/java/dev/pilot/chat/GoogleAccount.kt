package dev.pilot.chat

import android.accounts.Account
import android.app.Activity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.IntentSenderRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import com.google.android.gms.auth.api.identity.AuthorizationRequest
import com.google.android.gms.auth.api.identity.Identity
import com.google.android.gms.common.api.ApiException
import com.google.android.gms.common.api.CommonStatusCodes
import com.google.android.gms.common.api.Scope
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import org.json.JSONArray
import org.json.JSONObject

private const val GOOGLE_SETUP = "https://github.com/oliverruoff/pi.lot/blob/main/android/README.md#google"
private const val AUTH = "https://www.googleapis.com/auth/"
private data class Permission(val key: String, val label: String, val scope: String)
private val permissions = listOf(
    Permission("gmailRead", "Read Gmail messages", "gmail.readonly"),
    Permission("gmailSend", "Send email", "gmail.send"),
    Permission("calendarRead", "Read calendar events", "calendar.events.readonly"),
    Permission("calendarEdit", "Create, edit and delete events", "calendar.events"),
    Permission("drive", "Manage Drive files shared with pi.lot", "drive.file"),
    Permission("contacts", "Read contacts", "contacts.readonly")
)

internal fun googleRequest(clientId: String, email: String, selected: Set<String>): AuthorizationRequest {
    val required = if ("calendarEdit" in selected) selected - "calendarRead" else selected
    val scopes = listOf(Scope("openid"), Scope(AUTH + "userinfo.email")) +
        permissions.filter { it.key in required }.map { Scope(AUTH + it.scope) }
    return AuthorizationRequest.builder().setRequestedScopes(scopes)
        .setOptOutIncludingGrantedScopes(true).requestOfflineAccess(clientId)
        .apply {
            if (email.isBlank()) setPrompt(AuthorizationRequest.Prompt.CONSENT or AuthorizationRequest.Prompt.SELECT_ACCOUNT)
            else {
                setAccount(Account(email, "com.google"))
                setPrompt(AuthorizationRequest.Prompt.CONSENT)
            }
        }.build()
}

@Composable
fun GoogleAccountDialog(close: () -> Unit) {
    val context = LocalContext.current
    val uri = LocalUriHandler.current
    val scope = rememberCoroutineScope()
    val client = remember(context) { Identity.getAuthorizationClient(context) }
    val reply = Chat.google
    val info = reply?.optJSONObject("google")
    val clientId = info?.optString("clientId").orEmpty()
    val connected = info?.optBoolean("connected") == true
    val email = info?.optString("email").orEmpty()
    val granted = remember(info) {
        val grants = info?.optJSONArray("scopes") ?: JSONArray()
        List(grants.length()) { grants.optString(it) }.toSet()
    }
    var selected by remember(info) {
        mutableStateOf(if (connected) granted else setOf("gmailRead", "calendarRead"))
    }
    var requested by remember { mutableStateOf(emptySet<String>()) }
    var confirming by remember(info) { mutableStateOf(false) }
    var authorizing by remember(reply) { mutableStateOf(false) }
    var problem by remember { mutableStateOf("") }
    var waiting by remember { mutableStateOf("") }

    fun send(op: String, data: JSONObject = JSONObject()) {
        Chat.google = null
        problem = ""
        waiting = op
        if (!Chat.transmit(data.put("op", op))) {
            waiting = ""
            problem = "Can’t reach your pi.lot server."
        }
    }
    LaunchedEffect(Chat.online) {
        if (Chat.online) send("googleStatus")
    }
    LaunchedEffect(waiting, reply) {
        if (waiting.isEmpty()) return@LaunchedEffect
        if (Chat.google == null) {
            delay(if (waiting == "googleStatus") 10_000 else 40_000)
            problem = "No response. Check your connection and update the pi.lot server."
        }
        waiting = ""
    }

    fun finish(code: String?, failure: Throwable? = null) {
        authorizing = false
        if (code.isNullOrBlank()) {
            problem = when ((failure as? ApiException)?.statusCode) {
                CommonStatusCodes.DEVELOPER_ERROR -> "Check the Android package, signing SHA-1 and web client in Google Cloud."
                CommonStatusCodes.NETWORK_ERROR -> "Couldn’t reach Google. Check your internet connection."
                CommonStatusCodes.CANCELED -> "Google authorization canceled."
                else -> "Google didn’t authorize the connection. Check Google Play services and the server setup."
            }
            return
        }
        requested = selected
        send("googleConnect", JSONObject().put("code", code).put("scopes", JSONArray(selected)))
    }
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.StartIntentSenderForResult()) { result ->
        if (!authorizing || !Chat.online || Chat.google !== reply) return@rememberLauncherForActivityResult
        if (result.resultCode == Activity.RESULT_OK) {
            val auth = runCatching { client.getAuthorizationResultFromIntent(result.data).serverAuthCode }
            finish(auth.getOrNull(), auth.exceptionOrNull())
        } else {
            authorizing = false
            problem = "Google authorization canceled."
        }
    }
    fun connect() {
        problem = ""
        authorizing = true
        runCatching {
            client.authorize(googleRequest(clientId, email, selected)).addOnCompleteListener { task ->
                if (!scope.isActive || Chat.google !== reply || !authorizing) return@addOnCompleteListener
                val result = if (task.isSuccessful) task.result else null
                val intent = result?.pendingIntent
                if (intent == null) finish(result?.serverAuthCode, task.exception)
                else runCatching { launcher.launch(IntentSenderRequest.Builder(intent).build()) }
                    .onFailure { finish(null) }
            }
        }.onFailure { finish(null) }
    }

    val ready = Chat.online && waiting.isEmpty() && !authorizing
    AlertDialog(onDismissRequest = close, properties = secureDialog,
        title = { Text("Google account") }, text = {
            Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState())) {
                val error = problem.ifEmpty { reply?.optString("googleError").orEmpty() }
                if (error.isNotBlank()) Text(error, color = MaterialTheme.colorScheme.error)
                when {
                    !Chat.online -> Text("Waiting for your pi.lot server…")
                    !ready -> {
                        LinearProgressIndicator(Modifier.fillMaxWidth())
                        Text(when {
                            authorizing -> "Waiting for Google…"
                            waiting == "googleConnect" -> "Connecting your account…"
                            waiting == "googleDisconnect" -> "Disconnecting…"
                            else -> "Checking connection…"
                        }, Modifier.padding(top = 12.dp))
                    }
                    info == null -> TextButton({ send("googleStatus") }) { Text("Retry") }
                    clientId.isBlank() -> {
                        Text("Your server needs a one-time Google setup before you can connect.")
                        TextButton({ uri.openUri(GOOGLE_SETUP) }) { Text("Open setup guide") }
                    }
                    else -> {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Icon(if (connected) Icons.Default.CheckCircle else Icons.Default.AccountCircle,
                                null, tint = MaterialTheme.colorScheme.primary)
                            Column(Modifier.padding(start = 10.dp)) {
                                Text(if (connected) "Connected" else "Not connected", style = MaterialTheme.typography.titleSmall)
                                if (connected) Text(email)
                            }
                        }
                        Text("Choose what pi.lot can do on your server, even when your phone is offline. Google also shares your email address.",
                            Modifier.padding(vertical = 10.dp), style = MaterialTheme.typography.bodySmall)
                        HorizontalDivider()
                        for (p in permissions) {
                            val included = p.key == "calendarRead" && "calendarEdit" in selected
                            val checked = included || p.key in selected
                            Row(Modifier.fillMaxWidth().heightIn(min = 48.dp)
                                .toggleable(checked, enabled = !included, role = Role.Checkbox) {
                                    selected = if (it) selected + p.key else selected - p.key
                                }, verticalAlignment = Alignment.CenterVertically) {
                                Checkbox(checked, null, enabled = !included)
                                Column(Modifier.padding(start = 12.dp).weight(1f)) {
                                    Text(p.label)
                                    if (connected && p.key in requested && p.key !in granted && !included)
                                        Text("Not granted", style = MaterialTheme.typography.bodySmall,
                                            color = MaterialTheme.colorScheme.error)
                                }
                            }
                        }
                        if (connected) {
                            HorizontalDivider()
                            Text("Reconnect to apply changes. To switch accounts, disconnect first.",
                                Modifier.padding(top = 10.dp), style = MaterialTheme.typography.bodySmall)
                            TextButton({ confirming = true }) { Text("Disconnect") }
                        }
                    }
                }
            }
        }, confirmButton = {
            if (clientId.isNotBlank()) Button(::connect, enabled = ready && selected.isNotEmpty()) {
                Text(if (connected) "Reconnect" else "Connect")
            }
        }, dismissButton = { TextButton(close) { Text("Close") } })
    if (confirming) AlertDialog(onDismissRequest = { confirming = false }, properties = secureDialog,
        title = { Text("Disconnect Google account?") },
        text = { Text("This removes Google access for $email. Other pi.lot instances using the same Google account and project may need to reconnect.") },
        confirmButton = {
            TextButton({ confirming = false; send("googleDisconnect") }, enabled = ready) { Text("Disconnect account") }
        }, dismissButton = { TextButton({ confirming = false }) { Text("Cancel") } })
}
