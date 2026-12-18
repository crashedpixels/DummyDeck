package org.dummydeck.app

import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.lifecycle.viewmodel.compose.viewModel
import org.dummydeck.app.model.ConnectionState
import org.dummydeck.app.ui.DeckViewModel
import org.dummydeck.app.ui.screens.ConnectScreen
import org.dummydeck.app.ui.screens.DeckScreen
import org.dummydeck.app.ui.theme.DummyDeckTheme

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        // Android 15 forces edge-to-edge; opt in on every version so layouts behave the same.
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT)
        )
        super.onCreate(savedInstanceState)
        setContent {
            val vm: DeckViewModel = viewModel()
            val connState by vm.connectionState.collectAsState()
            val servers by vm.discoveredServers.collectAsState()
            val isScanning by vm.isScanning.collectAsState()
            val profiles by vm.profiles.collectAsState()
            val activeProfileId by vm.activeProfileId.collectAsState()
            val feedback by vm.lastFeedback.collectAsState()
            val keepScreenOn by vm.keepScreenOn.collectAsState()
            val buttonStates by vm.buttonStates.collectAsState()
            val layoutPrefs by vm.layoutPrefs.collectAsState()
            val buttonSteps by vm.buttonSteps.collectAsState()
            val padImages by vm.padImages.collectAsState()
            val canGoBack by vm.canGoBack.collectAsState()

            val onDeck = connState is ConnectionState.Connected || connState is ConnectionState.Reconnecting

            LaunchedEffect(keepScreenOn, onDeck) {
                if (keepScreenOn && onDeck) {
                    window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                } else {
                    window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                }
            }

            DummyDeckTheme {
                when (val state = connState) {
                    is ConnectionState.Connected, is ConnectionState.Reconnecting -> {
                        DeckScreen(
                            connectionState = state,
                            profiles = profiles,
                            activeProfileId = activeProfileId,
                            buttonStates = buttonStates,
                            buttonSteps = buttonSteps,
                            padImages = padImages,
                            canGoBack = canGoBack,
                            onBack = vm::goBack,
                            layoutPrefs = layoutPrefs,
                            onLayoutChange = vm::setLayoutPrefs,
                            lastFeedback = feedback,
                            keepScreenOn = keepScreenOn,
                            onSelectProfile = vm::selectProfile,
                            onPressButton = vm::pressButton,
                            onToggleKeepScreenOn = vm::toggleKeepScreenOn,
                            onRetryNow = vm::retryNow,
                            onDisconnect = vm::disconnect
                        )
                    }
                    else -> {
                        ConnectScreen(
                            initialHost = vm.savedHost,
                            initialPort = vm.savedPort,
                            initialPin = vm.savedPin,
                            connectionState = state,
                            discoveredServers = servers,
                            isScanning = isScanning,
                            onScan = vm::scanForServers,
                            onConnect = vm::connect
                        )
                    }
                }
            }
        }
    }
}
