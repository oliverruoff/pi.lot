package dev.pilot.chat

import android.Manifest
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
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1)
        }
        setContent {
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

@Composable
private fun Pairing(pair: (String, String) -> Unit) {
    var url by remember { mutableStateOf("") }
    var code by remember { mutableStateOf("") }
    val server = url.trim().toHttpUrlOrNull()?.takeIf {
        it.isHttps && it.username.isEmpty() && it.password.isEmpty() && it.query == null && it.fragment == null
    }
    Column(Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(28.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterVertically)) {
        Image(painterResource(R.drawable.pilot), null, Modifier.size(72.dp).clip(CircleShape))
        Text("pi.lot", style = MaterialTheme.typography.headlineLarge)
        Text("Verbinde dich mit deinem Tailnet. Der Einmalcode gilt drei Minuten. " +
            "Sende /pair an deinen Telegram-Bot oder führe diesen Befehl auf dem Server aus.")
        SelectionContainer {
            Text("docker exec pi-lot python -m companion pair", fontFamily = FontFamily.Monospace,
                style = MaterialTheme.typography.bodyMedium)
        }
        OutlinedTextField(url, { url = it }, Modifier.fillMaxWidth(), singleLine = true,
            label = { Text("Server-URL") }, placeholder = { Text("https://server.example.ts.net:8443") },
            supportingText = { server?.let { Text("Ziel: ${it.host} · Port ${it.port}") } })
        OutlinedTextField(code, { code = it.trim() }, Modifier.fillMaxWidth(), singleLine = true,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
            label = { Text("Einmalcode") }, visualTransformation = PasswordVisualTransformation())
        Button({ pair(server.toString(), code) }, Modifier.fillMaxWidth(),
            enabled = server != null && code.matches(Regex("[a-f0-9]{16}"))) { Text("Verbinden") }
        Text(Chat.status, style = MaterialTheme.typography.bodySmall)
    }
}
