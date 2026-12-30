package dev.pilot.chat

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.QrCodeScanner
import androidx.compose.material.icons.filled.Visibility
import androidx.compose.material.icons.filled.VisibilityOff
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            if (Chat.paired) LaunchedEffect(Unit) {
                if (Build.VERSION.SDK_INT >= 33 &&
                    checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                    requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1)
                }
            }
            // The live page may show login details or an MFA code during takeover.
            if (Live.windows.any { it.mine }) DisposableEffect(Unit) {
                window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
                onDispose { window.clearFlags(WindowManager.LayoutParams.FLAG_SECURE) }
            }
            MaterialTheme(colorScheme = if (isSystemInDarkTheme()) darkColorScheme(
                primary = Color(0xffffb571), onPrimary = Color(0xff482009),
                secondaryContainer = Color(0xff2b5165), onSecondaryContainer = Color(0xfffff2da),
                surfaceContainerLow = Color(0xff162e3e), surfaceContainer = Color(0xff193347),
                surfaceContainerHigh = Color(0xff203d50), surfaceContainerHighest = Color(0xff2a4a5e),
                surfaceVariant = Color(0xff284458), onSurfaceVariant = Color(0xffd0dee4),
                outline = Color(0xff94aebd),
                surface = Color(0xff142938), background = Color(0xff142938), onSurface = Color(0xfffff3df)
            ) else lightColorScheme(
                primary = Color(0xffa94716), onPrimary = Color.White,
                secondaryContainer = Color(0xffd0e7f2), onSecondaryContainer = Color(0xff183c53),
                surfaceContainerLow = Color(0xfffff9ed), surfaceContainer = Color(0xfffff5e1),
                surfaceContainerHigh = Color(0xfffff1db), surfaceContainerHighest = Color(0xfff5e7d0),
                surfaceVariant = Color(0xfff5e7d0), onSurfaceVariant = Color(0xff364f5b),
                outline = Color(0xff647b86),
                surface = Color(0xfffff8e9), background = Color(0xfffff8e9), onSurface = Color(0xff142c3d)
            )) {
                Surface(Modifier.fillMaxSize()) {
                    if (Chat.paired) Conversation {
                        startService(Intent(this@MainActivity, ChatService::class.java).setAction("forget"))
                    } else Pairing { url, code ->
                        startService(Intent(this@MainActivity, ChatService::class.java)
                            .putExtra("url", url).putExtra("code", code))
                    }
                }
            }
        }
    }

    override fun onStart() {
        super.onStart()
        Chat.visible = true
        ChatAlerts.read(this)
        startService(Intent(this, ChatService::class.java).setAction("visible"))
        Live.watch()
    }
    override fun onResume() {
        super.onResume()
        if (Chat.paired) startService(Intent(this, ChatService::class.java).setAction("visible"))
    }
    override fun onPause() {
        Vault.lock()
        if (Chat.paired && getSharedPreferences("appearance", 0).getBoolean("instant", false)) {
            startService(Intent(this, ChatService::class.java).setAction("background"))
        }
        super.onPause()
    }
    override fun onStop() {
        Chat.visible = false
        Live.watch()
        super.onStop()
    }
}

private val codeFormat = Regex("[a-f0-9]{16}")
private val separator = Regex("\\s+")

private fun serverUrl(url: String) = url.toHttpUrlOrNull()?.takeIf {
    url.startsWith("https://", ignoreCase = true) && url.none { it in "@\\?#" || it.isISOControl() }
}

private fun scanQr(context: Context, result: (String?) -> Unit) {
    val options = GmsBarcodeScannerOptions.Builder().setBarcodeFormats(Barcode.FORMAT_QR_CODE).build()
    GmsBarcodeScanning.getClient(context, options).startScan()
        .addOnSuccessListener { result(it.rawValue.orEmpty()) }
        .addOnFailureListener { result(null) }
}

@Composable
internal fun Pairing(scan: (Context, (String?) -> Unit) -> Unit = ::scanQr, pair: (String, String) -> Unit) {
    val context = LocalContext.current
    var url by remember { mutableStateOf("") }
    var code by remember { mutableStateOf("") }
    var reveal by remember { mutableStateOf(false) }
    var scanError by remember { mutableStateOf("") }
    val server = serverUrl(url)
    val invalidUrl = server == null && !"https://".startsWith(url, ignoreCase = true)
    val valid = code.matches(codeFormat)
    val connecting = Chat.status == Chat.CONNECTING

    fun clearError() {
        scanError = ""
        if (!connecting) Chat.status = ""
    }

    fun fill(value: String, scanned: Boolean = false) {
        clearError()
        val parts = value.trim().split(separator, limit = 2)
        val key = parts.getOrNull(1)?.lowercase()
        if (scanned && (serverUrl(parts.first()) == null || key?.matches(codeFormat) != true)) {
            code = ""
            scanError = "Invalid pi.lot code. Scan the QR code from your server."
            return
        }
        url = parts.first()
        if (key != null) {
            code = key
            reveal = false
        }
    }

    Column(Modifier.safeDrawingPadding().wrapContentWidth().widthIn(max = 480.dp)
        .fillMaxSize().verticalScroll(rememberScrollState()).padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp, Alignment.CenterVertically)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Image(painterResource(R.drawable.pilot), null, Modifier.size(56.dp).clip(CircleShape))
            Text("Connect to pi.lot", style = MaterialTheme.typography.headlineSmall)
        }
        SelectionContainer {
            Text("To set up your server, run ./deploy.sh setup in the pi.lot folder and choose Android.")
        }
        FilledTonalButton({
            scan(context) { value ->
                if (value == null) scanError = "Scanner unavailable. Try again or enter the details below."
                else fill(value, scanned = true)
            }
        }, Modifier.fillMaxWidth(), enabled = !connecting) {
            Icon(Icons.Default.QrCodeScanner, null)
            Spacer(Modifier.width(8.dp))
            Text("Scan QR code")
        }
        if (scanError.isNotEmpty()) Text(scanError, color = MaterialTheme.colorScheme.error)
        Text("Enter the server URL and code separately or paste both into the first field.")
        OutlinedTextField(url, { fill(it) }, Modifier.fillMaxWidth(), singleLine = true, enabled = !connecting,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, autoCorrectEnabled = false),
            label = { Text("Server URL") }, placeholder = { Text("https://server.example.ts.net:8443") },
            isError = invalidUrl,
            supportingText = {
                if (server != null) Text("Server · ${server.host} · Port ${server.port}")
                else if (invalidUrl) Text("Use an HTTPS URL without credentials, a query or a fragment.")
            })
        OutlinedTextField(code, { clearError(); code = it.trim().lowercase() }, Modifier.fillMaxWidth(), singleLine = true,
            enabled = !connecting, isError = code.length > 16 || code.any { it !in "0123456789abcdef" },
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
            label = { Text("One-time code") },
            visualTransformation = if (reveal) VisualTransformation.None else PasswordVisualTransformation(),
            trailingIcon = {
                IconButton({ reveal = !reveal }) {
                    if (reveal) Icon(Icons.Default.VisibilityOff, "Hide code")
                    else Icon(Icons.Default.Visibility, "Show code")
                }
            },
            supportingText = {
                if (code.isNotEmpty() && !valid) Text("Use 16 characters from 0–9 and a–f · ${code.length}/16")
                else Text("The code expires after three minutes.")
            })
        if (!connecting && Chat.status.isNotBlank()) Text(Chat.status, color = MaterialTheme.colorScheme.error)
        Button({ pair(server.toString(), code) }, Modifier.fillMaxWidth(),
            enabled = !connecting && server != null && valid) { Text(if (connecting) Chat.CONNECTING else "Connect") }
        Text("Get a new code on your server", style = MaterialTheme.typography.bodyMedium)
        SelectionContainer {
            Text("./deploy.sh pair", Modifier.fillMaxWidth()
                .background(MaterialTheme.colorScheme.secondaryContainer, MaterialTheme.shapes.medium)
                .padding(14.dp), fontFamily = FontFamily.Monospace, color = MaterialTheme.colorScheme.onSecondaryContainer)
        }
        Text("If you use Tailscale, connect both devices to the same tailnet. Telegram users can also send /pair to their bot.",
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}
