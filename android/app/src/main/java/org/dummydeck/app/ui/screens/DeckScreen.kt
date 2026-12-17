package org.dummydeck.app.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import org.dummydeck.app.model.ConnectionState
import org.dummydeck.app.model.DeckButtonItem
import org.dummydeck.app.model.DeckProfile
import org.dummydeck.app.ui.components.DeckPad
import org.dummydeck.app.ui.theme.DeckError
import org.dummydeck.app.ui.theme.DeckSuccess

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
        verticalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        // Top status & page selector bar
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .weight(1f)
                    .horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                Text(
                    text = "● $serverName",
                    color = if (reconnecting == null) DeckSuccess else MaterialTheme.colorScheme.onSurfaceVariant,
                    style = MaterialTheme.typography.labelMedium,
                    fontWeight = FontWeight.SemiBold,
                    maxLines = 1,
                    modifier = Modifier.padding(end = 4.dp)
                )
                profiles.forEach { profile ->
                    FilterChip(
                        selected = profile.id == activeProfile?.id,
                        onClick = { onSelectProfile(profile.id) },
                        label = { Text(profile.name, maxLines = 1) }
                    )
                }
            }
            TextButton(onClick = onToggleKeepScreenOn) {
                Text(if (keepScreenOn) "Awake ON" else "Awake OFF")
            }
            TextButton(onClick = onDisconnect) {
                Text("Disconnect", color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }

        if (reconnecting != null) {
            ReconnectBanner(reconnecting, onRetryNow)
        }

        // Pad grid: square pads sized to fit both the width and the height,
        // so every row stays on screen in portrait and landscape.
        BoxWithConstraints(
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth(),
            contentAlignment = Alignment.Center
        ) {
            if (activeProfile == null) {
                Text("This server has no pages yet.", color = MaterialTheme.colorScheme.onSurfaceVariant)
                return@BoxWithConstraints
            }
            val rows = activeProfile.rows
            val cols = activeProfile.cols
            val byWidth = (maxWidth - PadGap * (cols - 1)) / cols
            val byHeight = (maxHeight - PadGap * (rows - 1)) / rows
            val cell = minOf(byWidth, byHeight).coerceAtLeast(24.dp)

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

        // Action feedback footer
        Text(
            text = lastFeedback?.second ?: "Tap any pad to trigger its action on $serverName",
            color = when {
                lastFeedback == null -> MaterialTheme.colorScheme.onSurfaceVariant
                lastFeedback.first -> DeckSuccess
                else -> DeckError
            },
            style = MaterialTheme.typography.bodySmall,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )
    }
}

@Composable
private fun ReconnectBanner(state: ConnectionState.Reconnecting, onRetryNow: () -> Unit) {
    Surface(
        color = Color(0xFF3B2A0B),
        shape = RoundedCornerShape(10.dp),
        modifier = Modifier.fillMaxWidth()
    ) {
        Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 6.dp)
        ) {
            CircularProgressIndicator(
                strokeWidth = 2.dp,
                color = Color(0xFFF59E0B),
                modifier = Modifier.size(16.dp)
            )
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    "Connection lost — reconnecting (attempt ${state.attempt})",
                    color = Color(0xFFFDE68A),
                    style = MaterialTheme.typography.labelMedium
                )
                Text(
                    state.lastError,
                    color = Color(0xFFFDE68A).copy(alpha = 0.7f),
                    style = MaterialTheme.typography.bodySmall,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
            }
            TextButton(onClick = onRetryNow) { Text("Retry now", color = Color(0xFFFDE68A)) }
        }
    }
}
