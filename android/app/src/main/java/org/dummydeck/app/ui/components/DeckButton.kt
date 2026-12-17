package org.dummydeck.app.ui.components

import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.dummydeck.app.model.DeckButtonItem

private val OnColor = Color(0xFFFDE047)

@Composable
fun DeckPad(
    item: DeckButtonItem?,
    isOn: Boolean = false,
    size: Dp,
    enabled: Boolean,
    onPress: (DeckButtonItem) -> Unit,
    modifier: Modifier = Modifier
) {
    val haptic = LocalHapticFeedback.current
    val interaction = remember { MutableInteractionSource() }
    val isPressed by interaction.collectIsPressedAsState()
    val scale by animateFloatAsState(if (isPressed) 0.93f else 1f, label = "padScale")
    val shape = RoundedCornerShape((size.value * 0.18f).coerceIn(8f, 22f).dp)

    if (item == null) {
        Box(
            modifier = modifier
                .size(size)
                .clip(shape)
                .background(Color(0xFF0E121B))
                .border(1.dp, Color(0xFF1D2433), shape)
        )
        return
    }

    val baseColor = remember(item.colorHex) {
        runCatching { Color(android.graphics.Color.parseColor(item.colorHex)) }
            .getOrDefault(Color(0xFF334155))
    }
    val iconSize = (size.value * 0.34f).coerceIn(14f, 48f).sp
    val labelSize = (size.value * 0.12f).coerceIn(9f, 15f).sp

    Box(
        modifier = modifier
            .size(size)
            .scale(scale)
            .alpha(if (enabled) 1f else 0.45f)
            .clip(shape)
            .background(
                Brush.linearGradient(
                    listOf(baseColor.copy(alpha = 0.92f), baseColor.copy(alpha = 0.48f))
                )
            )
            .border(
                width = if (isOn) 3.dp else if (isPressed) 2.dp else 1.dp,
                color = when {
                    isOn -> OnColor
                    isPressed -> Color.White
                    else -> Color.White.copy(alpha = 0.16f)
                },
                shape = shape
            )
            .clickable(
                interactionSource = interaction,
                indication = null,
                enabled = enabled,
                onClickLabel = item.label.ifBlank { null },
                role = Role.Button
            ) {
                haptic.performHapticFeedback(HapticFeedbackType.LongPress)
                onPress(item)
            }
            .padding((size.value * 0.06f).coerceIn(3f, 10f).dp),
        contentAlignment = Alignment.Center
    ) {
        if (isOn) {
            Text(
                text = "ON",
                color = Color(0xFF1A1A1A),
                fontSize = (size.value * 0.09f).coerceIn(8f, 12f).sp,
                fontWeight = FontWeight.ExtraBold,
                modifier = Modifier
                    .align(Alignment.TopStart)
                    .background(OnColor, RoundedCornerShape(5.dp))
                    .padding(horizontal = 4.dp)
                    .semantics { contentDescription = "on" }
            )
        }
        Column(
            modifier = Modifier.fillMaxSize(),
            verticalArrangement = Arrangement.Center,
            horizontalAlignment = Alignment.CenterHorizontally
        ) {
            if (item.icon.isNotBlank()) {
                Text(
                    text = item.icon,
                    fontSize = iconSize,
                    lineHeight = iconSize,
                    textAlign = TextAlign.Center,
                    maxLines = 1
                )
            }
            if (item.label.isNotBlank() && size >= 52.dp) {
                Text(
                    text = item.label,
                    color = Color.White,
                    fontSize = labelSize,
                    lineHeight = labelSize * 1.15f,
                    fontWeight = FontWeight.SemiBold,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.padding(top = 4.dp)
                )
            }
        }
    }
}
