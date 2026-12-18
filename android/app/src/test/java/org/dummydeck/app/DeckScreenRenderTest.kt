package org.dummydeck.app

import android.graphics.Bitmap
import androidx.compose.ui.test.assertIsDisplayed
import androidx.activity.ComponentActivity
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.onAllNodesWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.dummydeck.app.model.ConnectionState
import org.dummydeck.app.model.DeckButtonItem
import org.dummydeck.app.model.DeckProfile
import org.dummydeck.app.ui.screens.ConnectScreen
import org.dummydeck.app.ui.screens.DeckScreen
import org.dummydeck.app.ui.theme.DummyDeckTheme
import org.dummydeck.app.ui.components.LayoutPanel
import org.dummydeck.app.model.Grid
import org.dummydeck.app.model.LayoutMode
import org.dummydeck.app.model.LayoutPrefs
import org.dummydeck.app.model.PadSize
import androidx.compose.foundation.background
import androidx.compose.ui.test.onNodeWithContentDescription
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File

/**
 * Lays out the real screens at phone sizes, checks every pad row fits on screen,
 * and writes pixel screenshots to app/build/screenshots.
 */
@RunWith(AndroidJUnit4::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class DeckScreenRenderTest {
    @get:Rule
    val compose = createAndroidComposeRule<ComponentActivity>()

    // The sample "Streaming" page from desktop/profiles.json.
    private val pads = listOf(
        Triple("Main Scene", "🎥", "#7C3AED") to "obs", Triple("BRB Scene", "☕", "#D97706") to "obs",
        Triple("Camera Only", "🧑‍💻", "#0EA5E9") to "obs", Triple("Clip Moment", "✂️", "#E11D48") to "twitch",
        Triple("Go Live", "🔴", "#DC2626") to "obs", Triple("Webcam", "📷", "#059669") to "obs",
        Triple("Mute Mic", "🎙️", "#EF4444") to "obs", Triple("Light Toggle", "💡", "#F59E0B") to "webhook",
        Triple("Back", "⬅️", "#475569") to "page", Triple("Discord Mute", "🔇", "#5865F2") to "discord",
        Triple("Record", "⏺️", "#DC2626") to "obs", Triple("Go Live", "📡", "#9146FF") to "twitch",
    )
    private val profile = DeckProfile(
        id = "main", name = "Streaming", rows = 3, cols = 4,
        buttons = pads.mapIndexed { i, (look, type) ->
            DeckButtonItem("b$i", i / 4, i % 4, if (i == 11) "On Air" else look.first, look.second, look.third, type)
        }
    )
    private val profiles = listOf(DeckProfile("g", "General", 3, 4, emptyList()), profile, DeckProfile("d", "DummyTuber", 2, 4, emptyList()))

    // A bigger 4×6 page, the kind you'd make for a tablet.
    private val bigPage = DeckProfile(
        id = "big", name = "Streaming", rows = 4, cols = 6,
        buttons = (0 until 24).map { i ->
            val (look, type) = pads[i % pads.size]
            DeckButtonItem("g$i", i / 6, i % 6, if (i < 12) look.first else "Scene ${i - 11}", look.second, look.third, type)
        }
    )

    private fun deckWith(page: DeckProfile, layout: LayoutPrefs) = compose.setContent {
        DummyDeckTheme {
            DeckScreen(
                connectionState = ConnectionState.Connected("Studio-PC"), profiles = listOf(profiles[0], page, profiles[2]),
                activeProfileId = page.id, buttonStates = mapOf("${page.id}/g0" to true, "${page.id}/b0" to true),
                layoutPrefs = layout, lastFeedback = true to "Scene: Main", keepScreenOn = true,
                onSelectProfile = {}, onPressButton = {}, onToggleKeepScreenOn = {}, onRetryNow = {}, onDisconnect = {}
            )
        }
    }

    @Test
    @Config(qualifiers = "w1280dp-h800dp-land-xhdpi")
    fun tabletFitToScreen() {
        deckWith(bigPage, LayoutPrefs(mode = LayoutMode.FIT, padSize = PadSize.LARGE))
        // 8 × 4 large pads fit, so all 24 show on one screen (no page dots).
        compose.onNodeWithText("Main Scene").assertIsDisplayed()
        compose.onNodeWithText("Scene 12").assertIsDisplayed()
        compose.onAllNodesWithContentDescription("Screen 1 of 2").assertCountEquals(0)
        save("tablet_fit")
    }

    @Test
    @Config(qualifiers = "w1280dp-h800dp-land-xhdpi")
    fun tabletAsDesigned() {
        deckWith(bigPage, LayoutPrefs(mode = LayoutMode.DESIGNED))
        compose.onNodeWithText("Scene 12").assertIsDisplayed()
        save("tablet_designed")
    }

    @Test
    @Config(qualifiers = "w411dp-h891dp-port-xxhdpi")
    fun phoneCustomGridSplitsIntoScreens() {
        deckWith(profile, LayoutPrefs(mode = LayoutMode.CUSTOM, portrait = Grid(3, 3)))
        // 12 pads in a 3×3 grid: the first 9 here, the rest one swipe away.
        compose.onNodeWithText("Main Scene").assertIsDisplayed()
        compose.onNodeWithText("Light Toggle").assertIsDisplayed()
        compose.onNodeWithContentDescription("Screen 1 of 2").assertIsDisplayed()
        save("phone_custom")
    }

    @Test
    @Config(qualifiers = "w411dp-h891dp-port-xxhdpi")
    fun layoutPanel() {
        compose.setContent {
            DummyDeckTheme {
                androidx.compose.foundation.layout.Box(androidx.compose.ui.Modifier.background(org.dummydeck.app.ui.theme.DeckSurfaceVariant)) {
                    LayoutPanel(LayoutPrefs(mode = LayoutMode.CUSTOM, portrait = Grid(3, 3)), isLandscape = false, currentGrid = Grid(3, 3), onChange = {})
                }
            }
        }
        compose.onNodeWithText("Custom").assertIsDisplayed()
        compose.onNodeWithContentDescription("Rows: 3").assertIsDisplayed()
        save("layout_panel")
    }

    private fun deck(state: ConnectionState) = compose.setContent {
        DummyDeckTheme {
            DeckScreen(
                connectionState = state, profiles = profiles, activeProfileId = "main",
                buttonStates = mapOf("main/b0" to true, "main/b1" to false, "main/b5" to true, "main/b11" to true),
                lastFeedback = true to "Scene: Main", keepScreenOn = true,
                onSelectProfile = {}, onPressButton = {}, onToggleKeepScreenOn = {}, onRetryNow = {}, onDisconnect = {}
            )
        }
    }

    /** Draws the activity's window into a bitmap (Compose's captureToImage never sees a redraw here). */
    private fun save(name: String) {
        compose.waitForIdle()
        val view = compose.activity.window.decorView
        val bitmap = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
        view.draw(android.graphics.Canvas(bitmap))
        val out = File("build/screenshots").apply { mkdirs() }
        File(out, "$name.png").outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    private fun assertAllRowsVisible() {
        // First and last pad of the grid, plus the footer under it.
        compose.onNodeWithText("Main Scene").assertIsDisplayed()
        compose.onNodeWithText("On Air").assertIsDisplayed()
        compose.onNodeWithText("Scene: Main").assertIsDisplayed()
    }

    @Test
    @Config(qualifiers = "w411dp-h891dp-port-xxhdpi")
    fun deckPortrait() {
        deck(ConnectionState.Connected("Studio-PC"))
        assertAllRowsVisible()
        save("deck_portrait")
    }

    @Test
    @Config(qualifiers = "w891dp-h411dp-land-xxhdpi")
    fun deckLandscape() {
        deck(ConnectionState.Connected("Studio-PC"))
        assertAllRowsVisible()
        save("deck_landscape")
    }

    @Test
    @Config(qualifiers = "w411dp-h891dp-port-xxhdpi")
    fun onLightShowsOnlyForActiveButtons() {
        deck(ConnectionState.Connected("Studio-PC"))
        compose.onAllNodesWithContentDescription("on").assertCountEquals(3)
    }

    @Test
    @Config(qualifiers = "w891dp-h411dp-land-xxhdpi")
    fun deckReconnecting() {
        deck(ConnectionState.Reconnecting("Studio-PC", 2, 2000, "Failed to connect to /192.168.1.42:8790"))
        save("deck_reconnecting")
        compose.onNodeWithText("Connection lost — reconnecting (attempt 2)").assertIsDisplayed()
        assertAllRowsVisible()
        save("deck_reconnecting")
    }

    @Test
    @Config(qualifiers = "w411dp-h891dp-port-xxhdpi")
    fun connectScreen() {
        compose.setContent {
            DummyDeckTheme {
                ConnectScreen(
                    initialHost = "", initialPort = "8790", initialPin = "",
                    connectionState = ConnectionState.Error("Invalid pairing PIN"),
                    discoveredServers = listOf(org.dummydeck.app.model.DiscoveredServer("Studio-PC", "192.168.1.42", 8790)),
                    isScanning = false, onScan = {}, onConnect = { _, _, _ -> }
                )
            }
        }
        compose.onNodeWithText("Studio-PC").assertIsDisplayed()
        save("connect")
    }
}
