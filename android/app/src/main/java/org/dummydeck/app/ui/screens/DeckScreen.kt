package org.dummydeck.app.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ExitToApp
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import org.dummydeck.app.model.ConnectionState
import org.dummydeck.app.model.DeckButtonItem
import org.dummydeck.app.model.DeckProfile
import org.dummydeck.app.ui.components.DeckPad
import org.dummydeck.app.ui.theme.BrandMark
import org.dummydeck.app.ui.theme.DeckError
import org.dummydeck.app.ui.theme.DeckInk
import org.dummydeck.app.ui.theme.DeckLine
import org.dummydeck.app.ui.theme.DeckMuted
import org.dummydeck.app.ui.theme.DeckSuccess
import org.dummydeck.app.ui.theme.DeckSurface
import org.dummydeck.app.ui.theme.DeckWarn
import org.dummydeck.app.ui.theme.DeckYellow

private val PadGap = 10.dp

@Composable
fun DeckScreen(
    connectionState: ConnectionState,
    profiles: List<DeckProfile>,
    activeProfileId: String,
    buttonStates: Map<String, Boolean>,
    lastFeedback: Pair<Boolean, String>?,
    keepScreenOn: Boolean,
    onSelectProfile: (String) -> Unit,
    onPressButton: (DeckButtonItem) -> Unit,
    onToggleKeepScreenOn: () -> Unit,
    onRetryNow: () -> Unit,
    onDisconnect: () -> Unit
) {
    val activeProfile = profiles.firstOrNull { it.id == activeProfileId } ?: profiles.firstOrNull()
    val reconnecting = connectionState as? ConnectionState.Reconnecting
    val serverName = when (connectionState) {
        is ConnectionState.Connected -> connectionState.serverName
        is ConnectionState.Reconnecting -> connectionState.serverName
        else -> ""
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(MaterialTheme.colorScheme.background)
            .windowInsetsPadding(WindowInsets.safeDrawing)
            .padding(horizontal = 14.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp)
    ) {
        // Top bar: brand + server and controls; page pills beside them on wide screens, below on narrow ones.
        val wide = LocalConfiguration.current.screenWidthDp >= 600
        val pills: @Composable (Modifier) -> Unit = { mod ->
            Row(
                modifier = mod.horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                profiles.forEach { profile ->
                    PagePill(profile.name, selected = profile.id == activeProfile?.id) { onSelectProfile(profile.id) }
                }
            }
        }
        Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            BrandMark(26.dp)
            Spacer(Modifier.width(10.dp))
            Column(if (wide) Modifier.widthIn(max = 220.dp) else Modifier.weight(1f)) {
                Text(serverName, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.size(7.dp).background(if (reconnecting == null) DeckSuccess else DeckWarn, CircleShape))
                    Spacer(Modifier.width(6.dp))
                    Text(
                        if (reconnecting == null) "Connected" else "Reconnecting…",
                        style = MaterialTheme.typography.labelSmall,
                        color = DeckMuted
                    )
                }
            }
            if (wide) {
                Spacer(Modifier.width(16.dp))
                pills(Modifier.weight(1f))
            }
            IconButton(
                onClick = onToggleKeepScreenOn,
                colors = IconButtonDefaults.iconButtonColors(contentColor = if (keepScreenOn) DeckYellow else DeckMuted)
            ) {
                Icon(Icons.Filled.Lock, contentDescription = if (keepScreenOn) "Keep screen awake: on" else "Keep screen awake: off")
            }
            IconButton(onClick = onDisconnect, colors = IconButtonDefaults.iconButtonColors(contentColor = DeckMuted)) {
                Icon(Icons.AutoMirrored.Filled.ExitToApp, contentDescription = "Disconnect")
            }
        }
        if (!wide) pills(Modifier.fillMaxWidth())

        if (reconnecting != null) ReconnectBanner(reconnecting, onRetryNow)

        // Pads sized to fit both width and height, so every row stays on screen in any orientation.
        BoxWithConstraints(modifier = Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
            if (activeProfile == null) {
                Text("This PC has no pages yet. Add one in Config Studio.", color = DeckMuted)
                return@BoxWithConstraints
            }
            val rows = activeProfile.rows
            val cols = activeProfile.cols
            val byWidth = (maxWidth - PadGap * (cols - 1)) / cols
            val byHeight = (maxHeight - PadGap * (rows - 1)) / rows
            val cell = minOf(byWidth, byHeight, 180.dp).coerceAtLeast(24.dp)

            Column(verticalArrangement = Arrangement.spacedBy(PadGap)) {
                for (row in 0 until rows) {
                    Row(horizontalArrangement = Arrangement.spacedBy(PadGap)) {
                        for (col in 0 until cols) {
                            val item = activeProfile.buttonAt(row, col)
                            DeckPad(
                                item = item,
                                isOn = item != null && buttonStates["${activeProfile.id}/${item.id}"] == true,
                                size = cell,
                                enabled = reconnecting == null,
                                onPress = onPressButton
                            )
                        }
                    }
                }
            }
        }

        // Result of the last press.
        Row(
            modifier = Modifier
                .clip(RoundedCornerShape(999.dp))
                .background(DeckSurface)
                .border(1.dp, DeckLine, RoundedCornerShape(999.dp))
                .padding(horizontal = 12.dp, vertical = 7.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            val color = when {
                lastFeedback == null -> DeckMuted
                lastFeedback.first -> DeckSuccess
                else -> DeckError
            }
            Box(Modifier.size(7.dp).background(color, CircleShape))
            Spacer(Modifier.width(8.dp))
            Text(
                text = lastFeedback?.second ?: "Tap a pad to run it on $serverName",
                color = if (lastFeedback == null) DeckMuted else DeckInk,
                style = MaterialTheme.typography.bodySmall,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
        }
    }
}

@Composable
private fun PagePill(name: String, selected: Boolean, onClick: () -> Unit) {
    Text(
        text = name,
        maxLines = 1,
        style = MaterialTheme.typography.labelLarge,
        color = if (selected) Color(0xFF111111) else DeckMuted,
        modifier = Modifier
            .clip(RoundedCornerShape(999.dp))
            .background(if (selected) DeckInk else DeckSurface)
            .border(1.dp, if (selected) DeckInk else DeckLine, RoundedCornerShape(999.dp))
            .clickable(role = Role.Tab, onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 8.dp)
    )
}

@Composable
private fun ReconnectBanner(state: ConnectionState.Reconnecting, onRetryNow: () -> Unit) {
    Surface(color = Color(0xFF2A2111), shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth()) {
        Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 6.dp)
        ) {
            CircularProgressIndicator(strokeWidth = 2.dp, color = DeckWarn, modifier = Modifier.size(16.dp))
            Column(modifier = Modifier.weight(1f)) {
                Text("Connection lost — reconnecting (attempt ${state.attempt})", color = Color(0xFFF6CF7A), style = MaterialTheme.typography.labelMedium)
                Text(
                    state.lastError,
                    color = Color(0xFFF6CF7A).copy(alpha = 0.7f),
                    style = MaterialTheme.typography.bodySmall,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
            }
            TextButton(onClick = onRetryNow) { Text("Retry now", color = DeckYellow, fontWeight = FontWeight.SemiBold) }
        }
    }
}
