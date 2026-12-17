package org.dummydeck.app

import android.graphics.Bitmap
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.captureToImage
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.onAllNodesWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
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
import org.robolectric.annotation.Config
import java.io.File

/**
 * Lays out the real screens at phone sizes and checks every pad row fits on screen.
 * Pixel screenshots are written to app/build/screenshots only when Robolectric native
 * graphics is available (add @GraphicsMode(NATIVE) and the nativeruntime dependency).
 */
@RunWith(AndroidJUnit4::class)
class DeckScreenRenderTest {
    @get:Rule
    val compose = createComposeRule()

    private val colors = listOf("#EF4444", "#10B981", "#3B82F6", "#2563EB", "#6366F1", "#F59E0B", "#EC4899", "#8B5CF6", "#14B8A6", "#DC2626")
    private val labels = listOf("Mute Mic", "Play / Pause", "Vol Down", "Vol Up", "Prev Track", "Next Track", "Screenshot", "Mute Audio", "Stream Deck", "Quick Thanks", "Open YouTube", "Go Live")
    private val profile = DeckProfile(
        id = "main", name = "General", rows = 3, cols = 4,
        buttons = labels.mapIndexed { i, l ->
            DeckButtonItem("b$i", i / 4, i % 4, l, "", colors[i % colors.size], "hotkey")
        }
    )
    private val profiles = listOf(profile, DeckProfile("s", "Streaming", 3, 4, emptyList()))

    private fun deck(state: ConnectionState) = compose.setContent {
        DummyDeckTheme {
            DeckScreen(
                connectionState = state, profiles = profiles, activeProfileId = "main",
                buttonStates = mapOf("main/b0" to true, "main/b1" to false),
                lastFeedback = true to "Pressed ctrl+shift+m", keepScreenOn = true,
                onSelectProfile = {}, onPressButton = {}, onToggleKeepScreenOn = {}, onRetryNow = {}, onDisconnect = {}
            )
        }
    }

    private fun save(name: String) = runCatching {
        val out = File("build/screenshots").apply { mkdirs() }
        File(out, "$name.png").outputStream().use {
            compose.onRoot().captureToImage().asAndroidBitmap().compress(Bitmap.CompressFormat.PNG, 100, it)
        }
    }

    private fun assertAllRowsVisible() {
        // First and last pad of the grid, plus the footer under it.
        compose.onNodeWithText("Mute Mic").assertIsDisplayed()
        compose.onNodeWithText("Go Live").assertIsDisplayed()
        compose.onNodeWithText("Pressed ctrl+shift+m").assertIsDisplayed()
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
        compose.onAllNodesWithContentDescription("on").assertCountEquals(1)
    }

    @Test
    @Config(qualifiers = "w891dp-h411dp-land-xxhdpi")
    fun deckReconnecting() {
        deck(ConnectionState.Reconnecting("Studio-PC", 2, 2000, "Failed to connect to /192.168.1.42:8790"))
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
