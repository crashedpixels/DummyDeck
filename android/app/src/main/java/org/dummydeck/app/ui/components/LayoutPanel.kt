package org.dummydeck.app.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.dummydeck.app.model.DeckLayout
import org.dummydeck.app.model.Grid
import org.dummydeck.app.model.LayoutMode
import org.dummydeck.app.model.LayoutPrefs
import org.dummydeck.app.model.PadSize
import org.dummydeck.app.ui.theme.DeckInk
import org.dummydeck.app.ui.theme.DeckLine
import org.dummydeck.app.ui.theme.DeckMuted
import org.dummydeck.app.ui.theme.DeckSurface
import org.dummydeck.app.ui.theme.DeckSurfaceHigh
import org.dummydeck.app.ui.theme.DeckYellow
import org.dummydeck.app.ui.theme.DeckYellowInk

/** Settings for how this device lays out pads (shown in a bottom sheet from the deck screen). */
@Composable
fun LayoutPanel(
    prefs: LayoutPrefs,
    isLandscape: Boolean,
    currentGrid: Grid,
    onChange: (LayoutPrefs) -> Unit,
    modifier: Modifier = Modifier
) {
    Column(modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Text("Layout on this device", style = MaterialTheme.typography.titleMedium)

        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            LayoutMode.entries.forEach { mode ->
                ModeRow(mode, selected = prefs.mode == mode) { onChange(prefs.copy(mode = mode)) }
            }
        }

        when (prefs.mode) {
            LayoutMode.FIT -> {
                Text("Pad size", style = MaterialTheme.typography.labelLarge, color = DeckMuted)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    PadSize.entries.forEach { size ->
                        Choice(size.label, selected = prefs.padSize == size, modifier = Modifier.weight(1f)) {
                            onChange(prefs.copy(padSize = size))
                        }
                    }
                }
            }
            LayoutMode.CUSTOM -> {
                val g = prefs.custom(isLandscape)
                Text(
                    if (isLandscape) "Landscape grid (rotate the device to set portrait)" else "Portrait grid (rotate the device to set landscape)",
                    style = MaterialTheme.typography.labelLarge,
                    color = DeckMuted
                )
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    Stepper("Rows", g.rows, 1, DeckLayout.MAX_ROWS, Modifier.weight(1f)) {
                        onChange(prefs.withCustom(isLandscape, g.copy(rows = it)))
                    }
                    Stepper("Columns", g.cols, 1, DeckLayout.MAX_COLS, Modifier.weight(1f)) {
                        onChange(prefs.withCustom(isLandscape, g.copy(cols = it)))
                    }
                }
            }
            LayoutMode.DESIGNED -> Unit
        }

        Text(
            "On this screen: ${currentGrid.rows} × ${currentGrid.cols} = ${currentGrid.cells} pads" +
                if (prefs.mode == LayoutMode.DESIGNED) "" else ". Pages with more pads continue on the next screen; swipe to see them.",
            style = MaterialTheme.typography.bodySmall,
            color = DeckMuted
        )
        Spacer(Modifier.size(8.dp))
    }
}

@Composable
private fun ModeRow(mode: LayoutMode, selected: Boolean, onClick: () -> Unit) {
    val shape = RoundedCornerShape(14.dp)
    Row(
        verticalAlignment = Alignment.CenterVertically,
        modifier = Modifier
            .fillMaxWidth()
            .clip(shape)
            .background(DeckSurface)
            .border(if (selected) 2.dp else 1.dp, if (selected) DeckYellow else DeckLine, shape)
            .clickable(role = Role.RadioButton, onClick = onClick)
            .padding(14.dp)
    ) {
        Box(
            Modifier.size(20.dp).clip(RoundedCornerShape(10.dp))
                .border(2.dp, if (selected) DeckYellow else DeckMuted, RoundedCornerShape(10.dp)),
            contentAlignment = Alignment.Center
        ) {
            if (selected) Box(Modifier.size(10.dp).background(DeckYellow, RoundedCornerShape(5.dp)))
        }
        Spacer(Modifier.width(12.dp))
        Column {
            Text(mode.label, style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.Bold)
            Text(mode.help, style = MaterialTheme.typography.bodySmall, color = DeckMuted)
        }
    }
}

@Composable
private fun Choice(label: String, selected: Boolean, modifier: Modifier = Modifier, onClick: () -> Unit) {
    val shape = RoundedCornerShape(12.dp)
    Text(
        label,
        textAlign = TextAlign.Center,
        fontWeight = FontWeight.SemiBold,
        color = if (selected) DeckYellowInk else DeckInk,
        modifier = modifier
            .clip(shape)
            .background(if (selected) DeckYellow else DeckSurface)
            .border(1.dp, if (selected) DeckYellow else DeckLine, shape)
            .clickable(role = Role.RadioButton, onClick = onClick)
            .padding(vertical = 12.dp)
    )
}

@Composable
private fun Stepper(label: String, value: Int, min: Int, max: Int, modifier: Modifier = Modifier, onValue: (Int) -> Unit) {
    val shape = RoundedCornerShape(12.dp)
    Column(modifier) {
        Text(label, style = MaterialTheme.typography.bodySmall, color = DeckMuted)
        Row(
            verticalAlignment = Alignment.CenterVertically,
            modifier = Modifier.padding(top = 6.dp).clip(shape).background(DeckSurface).border(1.dp, DeckLine, shape)
        ) {
            StepButton("−", "Fewer $label", enabled = value > min) { onValue(value - 1) }
            Text(
                "$value",
                fontSize = 20.sp,
                fontWeight = FontWeight.Bold,
                textAlign = TextAlign.Center,
                modifier = Modifier.weight(1f).semantics { contentDescription = "$label: $value" }
            )
            StepButton("+", "More $label", enabled = value < max) { onValue(value + 1) }
        }
    }
}

@Composable
private fun StepButton(symbol: String, description: String, enabled: Boolean, onClick: () -> Unit) {
    Box(
        contentAlignment = Alignment.Center,
        modifier = Modifier
            .size(48.dp)
            .background(DeckSurfaceHigh)
            .alpha(if (enabled) 1f else 0.35f)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .semantics { contentDescription = description }
    ) {
        Text(symbol, fontSize = 22.sp, fontWeight = FontWeight.Bold, color = Color.White)
    }
}
