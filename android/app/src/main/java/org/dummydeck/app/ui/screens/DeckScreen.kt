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
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.CompositionLocalProvider
import androidx.activity.compose.BackHandler
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.ui.graphics.ImageBitmap
import org.dummydeck.app.ui.components.LocalPadImages
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import org.dummydeck.app.model.DeckLayout
import org.dummydeck.app.model.Grid
import org.dummydeck.app.model.LayoutMode
import org.dummydeck.app.model.LayoutPrefs
import org.dummydeck.app.ui.components.LayoutPanel
import org.dummydeck.app.ui.theme.DeckSurfaceVariant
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
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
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
private val DotsHeight = 22.dp

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun DeckScreen(
    connectionState: ConnectionState,
    profiles: List<DeckProfile>,
    activeProfileId: String,
    buttonStates: Map<String, Boolean>,
    buttonSteps: Map<String, Int> = emptyMap(),
    padImages: Map<String, ImageBitmap> = emptyMap(),
    canGoBack: Boolean = false,
    onBack: () -> Unit = {},
    layoutPrefs: LayoutPrefs = LayoutPrefs(),
    onLayoutChange: (LayoutPrefs) -> Unit = {},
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

    var showLayout by rememberSaveable { mutableStateOf(false) }
    // Inside a folder: show Back, and let the system back gesture leave the folder.
    val inFolder = activeProfile?.folder == true || canGoBack
    BackHandler(enabled = inFolder, onBack = onBack)
    val isLandscape = LocalConfiguration.current.screenWidthDp > LocalConfiguration.current.screenHeightDp
    var shownGrid by remember { mutableStateOf(Grid(activeProfile?.rows ?: 3, activeProfile?.cols ?: 4)) }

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
                if (inFolder) {
                    BackPill(onBack)
                    if (activeProfile?.folder == true) PagePill(activeProfile.name, selected = true) {}
                }
                profiles.filterNot { it.folder }.forEach { profile ->
                    PagePill(profile.name, selected = !inFolder && profile.id == activeProfile?.id) { onSelectProfile(profile.id) }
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
            IconButton(onClick = { showLayout = true }, colors = IconButtonDefaults.iconButtonColors(contentColor = DeckMuted)) {
                Icon(Icons.Filled.Settings, contentDescription = "Layout")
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

        // The grid comes from the page (as designed) or from this device's layout setting.
        // Pads are sized to fit both width and height, so every row stays on screen in any orientation.
        CompositionLocalProvider(LocalPadImages provides padImages) {
        BoxWithConstraints(modifier = Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
            if (activeProfile == null) {
                Text("This PC has no pages yet. Add one in Config Studio.", color = DeckMuted)
                return@BoxWithConstraints
            }
            val flowing = layoutPrefs.mode != LayoutMode.DESIGNED
            val dotsSpace = if (flowing) DotsHeight else 0.dp
            val gridHeight = maxHeight - dotsSpace
            val grid = DeckLayout.gridFor(layoutPrefs, activeProfile, isLandscape, maxWidth.value, gridHeight.value)
            val screens = remember(activeProfile, grid, layoutPrefs.mode) { DeckLayout.screens(activeProfile, grid, layoutPrefs.mode) }
            SideEffect { shownGrid = grid }

            val byWidth = (maxWidth - PadGap * (grid.cols - 1)) / grid.cols
            val byHeight = (gridHeight - PadGap * (grid.rows - 1)) / grid.rows
            val cell = minOf(byWidth, byHeight, 180.dp).coerceAtLeast(24.dp)

            key(activeProfile.id, grid, layoutPrefs.mode) {
                val pager = rememberPagerState(pageCount = { screens.size })
                Column(horizontalAlignment = Alignment.CenterHorizontally) {
                    HorizontalPager(state = pager, modifier = Modifier.fillMaxWidth()) { index ->
                        Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                            PadGrid(screens[index], grid, cell, activeProfile.id, buttonStates, buttonSteps, reconnecting == null, onPressButton, showEmpty = !flowing)
                        }
                    }
                    if (screens.size > 1) PageDots(screens.size, pager.currentPage)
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

    if (showLayout) {
        ModalBottomSheet(onDismissRequest = { showLayout = false }, containerColor = DeckSurfaceVariant) {
            LayoutPanel(layoutPrefs, isLandscape, shownGrid, onLayoutChange)
        }
    }
}

@Composable
private fun PadGrid(
    cells: List<DeckButtonItem?>,
    grid: Grid,
    cell: androidx.compose.ui.unit.Dp,
    profileId: String,
    buttonStates: Map<String, Boolean>,
    buttonSteps: Map<String, Int>,
    enabled: Boolean,
    onPress: (DeckButtonItem) -> Unit,
    showEmpty: Boolean = true
) {
    Column(verticalArrangement = Arrangement.spacedBy(PadGap)) {
        for (row in 0 until grid.rows) {
            Row(horizontalArrangement = Arrangement.spacedBy(PadGap)) {
                for (col in 0 until grid.cols) {
                    val item = cells.getOrNull(row * grid.cols + col)
                    // Empty slots mark real positions only "as designed"; elsewhere they're just space.
                    if (item == null && !showEmpty) {
                        Spacer(Modifier.size(cell))
                        continue
                    }
                    DeckPad(
                        item = item,
                        isOn = item != null && buttonStates["$profileId/${item.id}"] == true,
                        step = item?.let { buttonSteps["$profileId/${it.id}"] },
                        size = cell,
                        enabled = enabled,
                        onPress = onPress
                    )
                }
            }
        }
    }
}

@Composable
private fun PageDots(count: Int, current: Int) {
    Row(
        horizontalArrangement = Arrangement.spacedBy(6.dp),
        verticalAlignment = Alignment.CenterVertically,
        modifier = Modifier.height(DotsHeight).semantics { contentDescription = "Screen ${current + 1} of $count" }
    ) {
        repeat(count) { i ->
            Box(
                Modifier
                    .size(width = if (i == current) 18.dp else 7.dp, height = 7.dp)
                    .clip(RoundedCornerShape(4.dp))
                    .background(if (i == current) DeckYellow else DeckLine)
            )
        }
    }
}

@Composable
private fun BackPill(onClick: () -> Unit) {
    Row(
        verticalAlignment = Alignment.CenterVertically,
        modifier = Modifier
            .clip(RoundedCornerShape(4.dp))
            .background(DeckYellow)
            .clickable(role = Role.Button, onClickLabel = "Back", onClick = onClick)
            .padding(start = 10.dp, end = 16.dp, top = 6.dp, bottom = 6.dp)
    ) {
        Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = null, tint = org.dummydeck.app.ui.theme.DeckYellowInk, modifier = Modifier.size(18.dp))
        Spacer(Modifier.width(6.dp))
        Text("Back", style = MaterialTheme.typography.labelLarge, color = org.dummydeck.app.ui.theme.DeckYellowInk)
    }
}

@Composable
private fun PagePill(name: String, selected: Boolean, onClick: () -> Unit) {
    Text(
        text = name,
        maxLines = 1,
        style = MaterialTheme.typography.labelLarge,
        color = if (selected) DeckInk else DeckMuted,
        modifier = Modifier
            .clickable(role = Role.Tab, onClick = onClick)
            .drawBehind {
                val bar = 3.dp.toPx()
                if (selected) drawRect(DeckYellow, topLeft = Offset(0f, size.height - bar), size = Size(size.width, bar))
            }
            .padding(horizontal = 16.dp, vertical = 8.dp)
    )
}

@Composable
private fun ReconnectBanner(state: ConnectionState.Reconnecting, onRetryNow: () -> Unit) {
    Surface(color = Color(0xFF433527), shape = RoundedCornerShape(6.dp), modifier = Modifier.fillMaxWidth()) {
        Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 6.dp)
        ) {
            CircularProgressIndicator(strokeWidth = 2.dp, color = DeckWarn, modifier = Modifier.size(16.dp))
            Column(modifier = Modifier.weight(1f)) {
                Text("Connection lost — reconnecting (attempt ${state.attempt})", color = Color(0xFFF0C08D), style = MaterialTheme.typography.labelMedium)
                Text(
                    state.lastError,
                    color = Color(0xFFF0C08D).copy(alpha = 0.7f),
                    style = MaterialTheme.typography.bodySmall,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
            }
            TextButton(onClick = onRetryNow) { Text("Retry now", color = DeckYellow, fontWeight = FontWeight.SemiBold) }
        }
    }
}
