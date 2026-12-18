package org.dummydeck.app.ui.theme

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.size
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

// Same palette as Config Studio: graphite with crash-test yellow.
val DeckBackground = Color(0xFF0D0E10)
val DeckSurface = Color(0xFF16181B)
val DeckSurfaceVariant = Color(0xFF1D2024)
val DeckSurfaceHigh = Color(0xFF25292E)
val DeckLine = Color(0xFF2B3036)
val DeckInk = Color(0xFFF3F2EE)
val DeckMuted = Color(0xFF9A9FA7)
val DeckYellow = Color(0xFFF2C21B)
val DeckYellowInk = Color(0xFF1B1600)
val DeckSuccess = Color(0xFF5AD08B)
val DeckWarn = Color(0xFFF2A21B)
val DeckError = Color(0xFFFF6157)

private val DummyDeckColorScheme = darkColorScheme(
    primary = DeckYellow,
    onPrimary = DeckYellowInk,
    secondary = DeckInk,
    onSecondary = Color(0xFF111111),
    background = DeckBackground,
    onBackground = DeckInk,
    surface = DeckSurface,
    onSurface = DeckInk,
    surfaceVariant = DeckSurfaceVariant,
    onSurfaceVariant = DeckMuted,
    surfaceContainer = DeckSurface,
    surfaceContainerHigh = DeckSurfaceVariant,
    surfaceContainerHighest = DeckSurfaceHigh,
    outline = DeckLine,
    outlineVariant = DeckLine,
    error = DeckError,
)

private val DeckTypography = Typography(
    headlineLarge = TextStyle(fontWeight = FontWeight.ExtraBold, fontSize = 34.sp, lineHeight = 38.sp, letterSpacing = (-0.5).sp),
    titleMedium = TextStyle(fontWeight = FontWeight.Bold, fontSize = 16.sp, lineHeight = 22.sp),
    labelLarge = TextStyle(fontWeight = FontWeight.SemiBold, fontSize = 14.sp, lineHeight = 20.sp),
)

@Composable
fun DummyDeckTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = DummyDeckColorScheme, typography = DeckTypography) {
        // Text outside a Material Surface would otherwise default to black.
        CompositionLocalProvider(LocalContentColor provides DeckInk, content = content)
    }
}

/** The crash-test target used as DummyDeck's logo. */
@Composable
fun BrandMark(size: Dp, modifier: Modifier = Modifier) {
    Canvas(modifier.size(size)) {
        val r = this.size.minDimension / 2f
        val stroke = r * 0.14f
        val inner = r - stroke / 2f
        drawCircle(Color(0xFF111214), radius = r)
        val box = Size(inner * 2, inner * 2)
        val topLeft = Offset(center.x - inner, center.y - inner)
        drawArc(DeckYellow, startAngle = -90f, sweepAngle = 90f, useCenter = true, topLeft = topLeft, size = box)
        drawArc(DeckYellow, startAngle = 90f, sweepAngle = 90f, useCenter = true, topLeft = topLeft, size = box)
        drawCircle(DeckYellow, radius = inner, style = Stroke(stroke))
        drawCircle(Color(0xFF111214), radius = r * 0.15f)
    }
}
