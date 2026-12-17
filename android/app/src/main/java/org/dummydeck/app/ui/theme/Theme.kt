package org.dummydeck.app.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

val DeckBackground = Color(0xFF07090E)
val DeckSurface = Color(0xFF131823)
val DeckSurfaceVariant = Color(0xFF1B2231)
val DeckAccent = Color(0xFF6366F1)
val DeckSuccess = Color(0xFF10B981)
val DeckError = Color(0xFFEF4444)

private val DummyDeckColorScheme = darkColorScheme(
    primary = DeckAccent,
    secondary = Color(0xFF8B5CF6),
    background = DeckBackground,
    surface = DeckSurface,
    surfaceVariant = DeckSurfaceVariant,
    onPrimary = Color.White,
    onBackground = Color(0xFFEEF2F7),
    onSurface = Color(0xFFEEF2F7),
    onSurfaceVariant = Color(0xFF8B9BB4),
    error = DeckError
)

@Composable
fun DummyDeckTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = DummyDeckColorScheme,
        content = content
    )
}
