package org.dummydeck.app

import android.content.Intent
import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import org.dummydeck.app.model.ConnectionState
import org.dummydeck.app.model.PairLink
import org.dummydeck.app.ui.DeckViewModel
import org.dummydeck.app.ui.screens.ConnectScreen
import org.dummydeck.app.ui.screens.DeckScreen
import org.dummydeck.app.ui.theme.DummyDeckTheme

class MainActivity : ComponentActivity() {
    private val vm: DeckViewModel by viewModels()

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        readPairLink(intent)
    }

    private fun readPairLink(intent: Intent?) {
        val uri = intent?.data ?: return
        if (uri.scheme != "dummydeck" || uri.isOpaque) return
        PairLink.of(uri.getQueryParameter("host"), uri.getQueryParameter("port"), uri.getQueryParameter("pin"))?.let(vm::offer)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        // Android 15 forces edge-to-edge; opt in on every version so layouts behave the same.
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT)
        )
        super.onCreate(savedInstanceState)
        if (savedInstanceState == null) readPairLink(intent)
        setContent {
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
            val pairLink by vm.pairLink.collectAsState()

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
                            initialHost = pairLink?.host ?: vm.savedHost,
                            initialPort = pairLink?.port?.toString() ?: vm.savedPort,
                            initialPin = pairLink?.pin ?: vm.savedPin,
                            scanned = pairLink != null,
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
