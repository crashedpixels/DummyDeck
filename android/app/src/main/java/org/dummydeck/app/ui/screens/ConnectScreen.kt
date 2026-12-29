package org.dummydeck.app.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.dummydeck.app.BuildConfig
import org.dummydeck.app.model.ConnectionState
import org.dummydeck.app.model.DiscoveredServer
import org.dummydeck.app.ui.theme.BrandMark
import org.dummydeck.app.ui.theme.DeckError
import org.dummydeck.app.ui.theme.DeckLine
import org.dummydeck.app.ui.theme.DeckMuted
import org.dummydeck.app.ui.theme.DeckSurface
import org.dummydeck.app.ui.theme.DeckSurfaceHigh
import org.dummydeck.app.ui.theme.DeckYellow

@Composable
fun ConnectScreen(
    initialHost: String,
    initialPort: String,
    initialPin: String,
    connectionState: ConnectionState,
    discoveredServers: List<DiscoveredServer>,
    isScanning: Boolean,
    onScan: () -> Unit,
    onConnect: (host: String, port: Int, pin: String) -> Unit,
    scanned: Boolean = false
) {
    var host by remember(initialHost) { mutableStateOf(initialHost) }
    var port by remember(initialPort) { mutableStateOf(initialPort.ifBlank { "8790" }) }
    var pin by remember(initialPin) { mutableStateOf(initialPin) }

    val connecting = connectionState is ConnectionState.Connecting
    val canConnect = host.isNotBlank() && pin.length == 6 && !connecting
    fun submit() {
        if (canConnect) onConnect(host, port.toIntOrNull() ?: 8790, pin)
    }
    val fieldColors = OutlinedTextFieldDefaults.colors(
        focusedBorderColor = DeckYellow,
        unfocusedBorderColor = DeckLine,
        focusedLabelColor = DeckYellow,
        cursorColor = DeckYellow,
    )

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(MaterialTheme.colorScheme.background)
            .windowInsetsPadding(WindowInsets.safeDrawing)
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 22.dp, vertical = 28.dp),
        horizontalAlignment = Alignment.CenterHorizontally
    ) {
        Column(
            modifier = Modifier.widthIn(max = 480.dp).fillMaxWidth(),
            verticalArrangement = Arrangement.spacedBy(14.dp)
        ) {
            BrandMark(56.dp)
            Column {
                Text("DummyDeck", style = MaterialTheme.typography.headlineLarge)
                Text(
                    "Your phone as a stream deck. Pair it with the DummyDeck server on your PC.",
                    style = MaterialTheme.typography.bodyMedium,
                    color = DeckMuted,
                    modifier = Modifier.padding(top = 4.dp)
                )
            }

            // Found on the network
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 10.dp)) {
                Text("On your network", style = MaterialTheme.typography.titleMedium, modifier = Modifier.weight(1f))
                if (isScanning) {
                    CircularProgressIndicator(strokeWidth = 2.dp, color = DeckYellow, modifier = Modifier.size(18.dp))
                } else {
                    TextButton(onClick = onScan) {
                        Icon(Icons.Filled.Refresh, contentDescription = null, tint = DeckYellow, modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(6.dp))
                        Text("Scan", color = DeckYellow)
                    }
                }
            }
            discoveredServers.forEach { server ->
                val selected = server.host == host && server.wsPort.toString() == port
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(6.dp))
                        .background(DeckSurface)
                        .border(if (selected) 2.dp else 1.dp, if (selected) DeckYellow else DeckLine, RoundedCornerShape(6.dp))
                        .clickable(enabled = !connecting) {
                            host = server.host
                            port = server.wsPort.toString()
                            if (pin.length == 6) onConnect(server.host, server.wsPort, pin)
                        }
                        .padding(14.dp)
                ) {
                    Box(
                        Modifier.size(40.dp).clip(RoundedCornerShape(10.dp)).background(DeckSurfaceHigh),
                        contentAlignment = Alignment.Center
                    ) { Text("PC", fontWeight = FontWeight.ExtraBold, fontSize = 13.sp) }
                    Spacer(Modifier.width(12.dp))
                    Column(Modifier.weight(1f)) {
                        Text(server.name, style = MaterialTheme.typography.titleMedium)
                        Text(
                            server.displayAddress + if (pin.length == 6) " · tap to connect" else " · enter the PIN below",
                            style = MaterialTheme.typography.bodySmall,
                            color = DeckMuted
                        )
                    }
                    Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, contentDescription = null, tint = DeckMuted)
                }
            }
            if (!isScanning && discoveredServers.isEmpty()) {
                Text(
                    text = "Nothing found yet. Check that DummyDeck is running on a PC on the same Wi-Fi and " +
                        "that its firewall allows UDP 42069, or type the PC's address below.",
                    style = MaterialTheme.typography.bodySmall,
                    color = DeckMuted
                )
            }

            OutlinedTextField(
                value = pin,
                onValueChange = { pin = it.filter(Char::isDigit).take(6) },
                label = { Text("Pairing PIN") },
                placeholder = { Text("6 digits") },
                singleLine = true,
                textStyle = TextStyle(fontFamily = FontFamily.Monospace, fontSize = 22.sp, letterSpacing = 6.sp, textAlign = TextAlign.Center),
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.NumberPassword, imeAction = ImeAction.Go),
                keyboardActions = KeyboardActions(onGo = { submit() }),
                colors = fieldColors,
                modifier = Modifier.fillMaxWidth().padding(top = 6.dp)
            )
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                OutlinedTextField(
                    value = host,
                    onValueChange = { host = it.trim() },
                    label = { Text("PC address") },
                    placeholder = { Text("192.168.1.42") },
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Next),
                    colors = fieldColors,
                    modifier = Modifier.weight(1.6f)
                )
                OutlinedTextField(
                    value = port,
                    onValueChange = { port = it.filter(Char::isDigit).take(5) },
                    label = { Text("Port") },
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number, imeAction = ImeAction.Next),
                    colors = fieldColors,
                    modifier = Modifier.weight(1f)
                )
            }

            if (scanned && connectionState is ConnectionState.Disconnected) {
                Text("Code scanned. Press Connect to pair with $initialHost.", color = DeckYellow, style = MaterialTheme.typography.bodyMedium)
            }
            if (connectionState is ConnectionState.Error) {
                Text(connectionState.message, color = DeckError, style = MaterialTheme.typography.bodySmall)
            }

            Button(
                onClick = ::submit,
                enabled = canConnect,
                modifier = Modifier.fillMaxWidth().height(52.dp),
                shape = RoundedCornerShape(6.dp)
            ) {
                if (connecting) {
                    CircularProgressIndicator(strokeWidth = 2.dp, color = MaterialTheme.colorScheme.onPrimary, modifier = Modifier.size(22.dp))
                } else {
                    Text("Connect", fontWeight = FontWeight.Bold, fontSize = 16.sp)
                }
            }

            Text(
                text = "Easiest: scan the QR code in the DummyDeck window on your PC with this phone's camera. The PIN is shown there too.",
                style = MaterialTheme.typography.bodySmall,
                color = DeckMuted
            )
            Text(
                text = "DummyDeck ${BuildConfig.VERSION_NAME}",
                style = MaterialTheme.typography.labelSmall,
                color = DeckMuted.copy(alpha = 0.6f),
                modifier = Modifier.padding(top = 8.dp)
            )
        }
    }
}
