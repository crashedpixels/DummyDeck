package org.opendeck.app.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import org.opendeck.app.model.DeckButtonItem
import org.opendeck.app.model.DeckProfile
import org.opendeck.app.ui.components.DeckPad
import org.opendeck.app.ui.theme.DeckError
import org.opendeck.app.ui.theme.DeckSuccess

@Composable
fun DeckScreen(
    serverName: String,
    profiles: List<DeckProfile>,
    activeProfileId: String,
    lastFeedback: Pair<Boolean, String>?,
    keepScreenOn: Boolean,
    onSelectProfile: (String) -> Unit,
    onPressButton: (DeckButtonItem) -> Unit,
    onToggleKeepScreenOn: () -> Unit,
    onDisconnect: () -> Unit
) {
    val activeProfile = profiles.firstOrNull { it.id == activeProfileId } ?: profiles.firstOrNull()

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(MaterialTheme.colorScheme.background)
            .padding(horizontal = 14.dp, vertical = 10.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp)
    ) {
        // Top status & page selector bar
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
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
                    color = DeckSuccess,
                    style = MaterialTheme.typography.labelMedium,
                    fontWeight = FontWeight.SemiBold,
                    modifier = Modifier.padding(end = 4.dp)
                )
                profiles.forEach { profile ->
                    FilterChip(
                        selected = profile.id == activeProfile?.id,
                        onClick = { onSelectProfile(profile.id) },
                        label = { Text(profile.name) }
                    )
                }
            }

            Spacer(modifier = Modifier.width(6.dp))
            TextButton(onClick = onToggleKeepScreenOn) {
                Text(if (keepScreenOn) "Awake ON" else "Awake OFF")
            }
            TextButton(onClick = onDisconnect) {
                Text("Disconnect", color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }

        // Responsive Stream Deck pad grid
        if (activeProfile != null) {
            Column(
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth(),
                verticalArrangement = Arrangement.spacedBy(10.dp, Alignment.CenterVertically)
            ) {
                for (row in 0 until activeProfile.rows) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(10.dp)
                    ) {
                        for (col in 0 until activeProfile.cols) {
                            DeckPad(
                                item = activeProfile.buttonAt(row, col),
                                onPress = onPressButton,
                                modifier = Modifier.weight(1f)
                            )
                        }
                    }
                }
            }
        }

        // Action feedback footer
        Text(
            text = lastFeedback?.second ?: "Tap any pad to trigger action on $serverName",
            color = when {
                lastFeedback == null -> MaterialTheme.colorScheme.onSurfaceVariant
                lastFeedback.first -> DeckSuccess
                else -> DeckError
            },
            style = MaterialTheme.typography.bodySmall,
            modifier = Modifier.padding(bottom = 4.dp)
        )
    }
}
