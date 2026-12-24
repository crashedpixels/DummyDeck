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
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.runtime.Composable
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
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

/** Pad images loaded from the PC, by id (provided by the deck screen; tests provide their own). */
val LocalPadImages = compositionLocalOf<Map<String, ImageBitmap>> { emptyMap() }

/** Short tag shown on pads that drive an app (same as Config Studio). */
private val APP_TAGS = mapOf(
    "obs" to "OBS", "vts" to "VTS", "dummytuber" to "DT", "dummypsc" to "PS", "dummylauncher" to "DL", "steam" to "ST", "twitch" to "TW",
    "discord" to "DC", "goxlr" to "GX", "goxlr_app" to "GX", "streamerbot" to "SB", "nesthub" to "NH", "homeassistant" to "HA", "music" to "♪",
    "warudo" to "WA", "timer" to "⏱", "pulsoid" to "♥", "hyperate" to "♥", "hue" to "HU",
    "keylight" to "KL", "wled" to "WL", "nanoleaf" to "NL", "govee" to "GV", "lifx" to "LX", "pc" to "PC",
)

@Composable
fun DeckPad(
    item: DeckButtonItem?,
    isOn: Boolean = false,
    step: Int? = null,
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

    val look = item.lookFor(isOn, step)
    val label = look.label.orEmpty()
    val base = remember(look.colorHex) {
        runCatching { Color(android.graphics.Color.parseColor(look.colorHex)) }.getOrDefault(Color(0xFF475569))
    }
    val top = remember(base) { lerp(base, Color.White, 0.08f) }
    val bottom = remember(base) { lerp(base, Color.Black, 0.45f) }
    val iconSize = (size.value * 0.34f).coerceIn(14f, 48f).sp
    val iconImage = (size.value * 0.38f).coerceIn(16f, 56f).dp
    val labelSize = (size.value * 0.12f).coerceIn(9f, 15f).sp
    val chipSize = (size.value * 0.085f).coerceIn(8f, 11f).sp
    val tag = APP_TAGS[item.actionType]
    val bitmap = look.image?.let { LocalPadImages.current[it] }
    val fill = bitmap != null && item.imageMode != "icon"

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
            .clickable(
                interactionSource = interaction,
                indication = null,
                enabled = enabled,
                onClickLabel = label.ifBlank { null },
                role = Role.Button
            ) {
                haptic.performHapticFeedback(HapticFeedbackType.LongPress)
                onPress(item)
            }
            .semantics { if (label.isNotBlank()) contentDescription = label },
        contentAlignment = Alignment.Center
    ) {
        if (fill) {
            // A full-bleed image (e.g. a logo), with the label on a dark fade along the bottom.
            Image(bitmap!!, contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
            if (label.isNotBlank() && size >= 52.dp) {
                Text(
                    text = label,
                    color = Color.White,
                    fontSize = labelSize,
                    fontWeight = FontWeight.Bold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    textAlign = TextAlign.Center,
                    modifier = Modifier
                        .align(Alignment.BottomCenter)
                        .fillMaxWidth()
                        .background(Brush.verticalGradient(listOf(Color.Transparent, Color.Black.copy(alpha = 0.72f))))
                        .padding(start = 4.dp, end = 4.dp, top = 14.dp, bottom = 6.dp)
                )
            }
        }
        Box(Modifier.fillMaxSize().padding((size.value * 0.06f).coerceIn(3f, 10f).dp)) {
            if (!fill) {
                Column(
                    modifier = Modifier.fillMaxSize(),
                    verticalArrangement = Arrangement.Center,
                    horizontalAlignment = Alignment.CenterHorizontally
                ) {
                    if (bitmap != null) {
                        Image(bitmap, contentDescription = null, contentScale = ContentScale.Fit, modifier = Modifier.size(iconImage))
                    } else if (!look.icon.isNullOrBlank()) {
                        Text(text = look.icon, fontSize = iconSize, lineHeight = iconSize, textAlign = TextAlign.Center, maxLines = 1)
                    }
                    if (label.isNotBlank() && size >= 52.dp) {
                        Text(
                            text = label,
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
            if (isOn) {
                Badge("ON", DeckYellow, DeckYellowInk, chipSize, Modifier.align(Alignment.TopStart).semantics { contentDescription = "on" })
            }
            if (tag != null && size >= 60.dp) {
                Badge(tag, Color.Black.copy(alpha = if (fill) 0.45f else 0f), Color.White.copy(alpha = 0.8f), chipSize, Modifier.align(Alignment.TopEnd))
            }
            if (item.steps.size > 1 && size >= 60.dp) {
                val n = item.steps.size
                Badge("${(step ?: 0).mod(n) + 1}/$n", Color.Black.copy(alpha = 0.45f), Color.White, chipSize,
                    Modifier.align(Alignment.BottomEnd).semantics { contentDescription = "step ${(step ?: 0).mod(n) + 1} of $n" })
            }
            if (item.actionType == "folder" && size >= 60.dp) {
                Badge("▸", Color.Black.copy(alpha = 0.45f), Color.White, chipSize,
                    Modifier.align(if (fill) Alignment.TopStart else Alignment.BottomStart).semantics { contentDescription = "folder" })
            }
        }
        // Border on top of everything, including full-bleed images.
        Box(
            Modifier.fillMaxSize().border(
                width = if (isOn) 3.dp else if (isPressed) 2.dp else 1.dp,
                color = when {
                    isOn -> DeckYellow
                    isPressed -> Color.White
                    else -> Color.White.copy(alpha = 0.10f)
                },
                shape = shape
            )
        )
    }
}

@Composable
private fun Badge(text: String, bg: Color, fg: Color, size: androidx.compose.ui.unit.TextUnit, modifier: Modifier) {
    Text(
        text = text,
        color = fg,
        fontSize = size,
        fontWeight = FontWeight.ExtraBold,
        modifier = modifier.background(bg, RoundedCornerShape(5.dp)).padding(horizontal = 4.dp)
    )
}
