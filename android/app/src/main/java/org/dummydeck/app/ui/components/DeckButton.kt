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
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.draw.scale
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.lerp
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
import org.dummydeck.app.ui.theme.DeckLine
import org.dummydeck.app.ui.theme.DeckYellow
import org.dummydeck.app.ui.theme.DeckYellowInk

/** Short tag shown on pads that drive an app (same as Config Studio). */
private val APP_TAGS = mapOf(
    "obs" to "OBS", "vts" to "VTS", "dummytuber" to "DT", "twitch" to "TW",
    "discord" to "DC", "goxlr" to "GX", "goxlr_app" to "GX", "streamerbot" to "SB",
)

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
    val scale by animateFloatAsState(if (isPressed) 0.94f else 1f, label = "padScale")
    val corner = (size.value * 0.2f).coerceIn(8f, 24f).dp
    val shape = RoundedCornerShape(corner)

    if (item == null) {
        // Empty slot: a faint dashed outline, like an unassigned key.
        Box(
            modifier = modifier
                .size(size)
                .drawBehind {
                    val stroke = 1.5.dp.toPx()
                    drawRoundRect(
                        color = DeckLine,
                        topLeft = Offset(stroke / 2, stroke / 2),
                        size = Size(this.size.width - stroke, this.size.height - stroke),
                        cornerRadius = CornerRadius(corner.toPx()),
                        style = Stroke(width = stroke, pathEffect = androidx.compose.ui.graphics.PathEffect.dashPathEffect(floatArrayOf(10f, 8f)))
                    )
                }
        )
        return
    }

    val base = remember(item.colorHex) {
        runCatching { Color(android.graphics.Color.parseColor(item.colorHex)) }.getOrDefault(Color(0xFF475569))
    }
    val top = remember(base) { lerp(base, Color.White, 0.08f) }
    val bottom = remember(base) { lerp(base, Color.Black, 0.45f) }
    val iconSize = (size.value * 0.34f).coerceIn(14f, 48f).sp
    val labelSize = (size.value * 0.12f).coerceIn(9f, 15f).sp
    val chipSize = (size.value * 0.085f).coerceIn(8f, 11f).sp
    val tag = APP_TAGS[item.actionType]

    Box(
        modifier = modifier
            .size(size)
            .scale(scale)
            .alpha(if (enabled) 1f else 0.45f)
            .shadow(
                elevation = if (isOn) 14.dp else 6.dp,
                shape = shape,
                ambientColor = if (isOn) DeckYellow else Color.Black,
                spotColor = if (isOn) DeckYellow else Color.Black
            )
            .clip(shape)
            .background(Brush.linearGradient(listOf(top, bottom)))
            // Top sheen, like a lit key cap.
            .background(Brush.verticalGradient(0f to Color.White.copy(alpha = 0.12f), 0.35f to Color.Transparent))
            .border(
                width = if (isOn) 3.dp else if (isPressed) 2.dp else 1.dp,
                color = when {
                    isOn -> DeckYellow
                    isPressed -> Color.White
                    else -> Color.White.copy(alpha = 0.10f)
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
                color = DeckYellowInk,
                fontSize = chipSize,
                fontWeight = FontWeight.ExtraBold,
                modifier = Modifier
                    .align(Alignment.TopStart)
                    .background(DeckYellow, RoundedCornerShape(5.dp))
                    .padding(horizontal = 4.dp)
                    .semantics { contentDescription = "on" }
            )
        }
        if (tag != null && size >= 60.dp) {
            Text(
                text = tag,
                color = Color.White.copy(alpha = 0.75f),
                fontSize = chipSize,
                fontWeight = FontWeight.Bold,
                modifier = Modifier.align(Alignment.TopEnd)
            )
        }
        Column(
            modifier = Modifier.fillMaxSize(),
            verticalArrangement = Arrangement.Center,
            horizontalAlignment = Alignment.CenterHorizontally
        ) {
            if (item.icon.isNotBlank()) {
                Text(text = item.icon, fontSize = iconSize, lineHeight = iconSize, textAlign = TextAlign.Center, maxLines = 1)
            }
            if (item.label.isNotBlank() && size >= 52.dp) {
                Text(
                    text = item.label,
                    color = Color.White,
                    fontSize = labelSize,
                    lineHeight = labelSize * 1.15f,
                    fontWeight = FontWeight.Bold,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.padding(top = 4.dp)
                )
            }
        }
    }
}
