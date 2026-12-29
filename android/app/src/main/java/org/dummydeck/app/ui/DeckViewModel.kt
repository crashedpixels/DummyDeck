package org.dummydeck.app.ui

import android.app.Application
import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import org.dummydeck.app.model.ConnectionState
import org.dummydeck.app.model.DeckButtonItem
import org.dummydeck.app.model.DeckLayout
import org.dummydeck.app.model.DeckProfile
import org.dummydeck.app.model.Grid
import org.dummydeck.app.model.LayoutMode
import org.dummydeck.app.model.LayoutPrefs
import org.dummydeck.app.model.LiveInfo
import org.dummydeck.app.model.PadSize
import org.dummydeck.app.model.PairLink
import org.dummydeck.app.model.DiscoveredServer
import androidx.compose.ui.graphics.ImageBitmap
import org.dummydeck.app.network.DeckSocketClient
import org.dummydeck.app.network.PadImageStore
import org.dummydeck.app.network.ServerDiscovery

class DeckViewModel(application: Application) : AndroidViewModel(application), DeckSocketClient.Listener {
    private data class Target(val host: String, val port: Int, val pin: String)

    private val prefs = application.getSharedPreferences("dummydeck_prefs", Context.MODE_PRIVATE)
    private val socketClient = DeckSocketClient(this)
    private val connectivity = application.getSystemService(ConnectivityManager::class.java)

    private val _connectionState = MutableStateFlow<ConnectionState>(ConnectionState.Disconnected)
    val connectionState: StateFlow<ConnectionState> = _connectionState.asStateFlow()

    private val _discoveredServers = MutableStateFlow<List<DiscoveredServer>>(emptyList())
    val discoveredServers: StateFlow<List<DiscoveredServer>> = _discoveredServers.asStateFlow()

    private val _isScanning = MutableStateFlow(false)
    val isScanning: StateFlow<Boolean> = _isScanning.asStateFlow()

    // As saved on the PC; _profiles has the live text filled in.
    private var savedProfiles: List<DeckProfile> = emptyList()
    private var live = LiveInfo()
    private val _profiles = MutableStateFlow<List<DeckProfile>>(emptyList())
    val profiles: StateFlow<List<DeckProfile>> = _profiles.asStateFlow()

    private val _activeProfileId = MutableStateFlow("default")
    val activeProfileId: StateFlow<String> = _activeProfileId.asStateFlow()

    private val imageStore = PadImageStore(java.io.File(application.cacheDir, "pad-images"))
    val padImages: StateFlow<Map<String, ImageBitmap>> = imageStore.images

    private val _buttonSteps = MutableStateFlow<Map<String, Int>>(emptyMap())
    val buttonSteps: StateFlow<Map<String, Int>> = _buttonSteps.asStateFlow()

    private val _canGoBack = MutableStateFlow(false)
    val canGoBack: StateFlow<Boolean> = _canGoBack.asStateFlow()

    private val _buttonStates = MutableStateFlow<Map<String, Boolean>>(emptyMap())
    val buttonStates: StateFlow<Map<String, Boolean>> = _buttonStates.asStateFlow()

    private val _lastFeedback = MutableStateFlow<Pair<Boolean, String>?>(null)
    val lastFeedback: StateFlow<Pair<Boolean, String>?> = _lastFeedback.asStateFlow()

    private val _keepScreenOn = MutableStateFlow(prefs.getBoolean("keep_screen_on", true))
    val keepScreenOn: StateFlow<Boolean> = _keepScreenOn.asStateFlow()

    private val _layoutPrefs = MutableStateFlow(loadLayout())
    val layoutPrefs: StateFlow<LayoutPrefs> = _layoutPrefs.asStateFlow()

    private val _pairLink = MutableStateFlow<PairLink?>(null)
    val pairLink: StateFlow<PairLink?> = _pairLink.asStateFlow()

    val savedHost: String get() = prefs.getString("host", "") ?: ""
    val savedPort: String get() = prefs.getString("port", "8790") ?: "8790"
    val savedPin: String get() = prefs.getString("pin", "") ?: ""

    // Only touched on the main thread (socket callbacks are re-posted there).
    private var target: Target? = null
    private var sessionServerName: String? = null
    private var reconnectAttempt = 0
    private var reconnectJob: Job? = null
    private var scanJob: Job? = null

    private val networkCallback = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) {
            onMain { if (_connectionState.value is ConnectionState.Reconnecting) retryNow() }
        }
    }

    init {
        runCatching { connectivity?.registerDefaultNetworkCallback(networkCallback) }
        scanForServers()
    }

    private fun onMain(block: () -> Unit) {
        viewModelScope.launch { block() }
    }

    fun scanForServers() {
        if (scanJob?.isActive == true) return
        scanJob = viewModelScope.launch {
            _isScanning.value = true
            _discoveredServers.value = ServerDiscovery.discover()
            _isScanning.value = false
        }
    }

    /** A pairing code was scanned: show the connect screen with it filled in. */
    fun offer(link: PairLink) {
        disconnect()
        _pairLink.value = link
    }

    fun connect(host: String, port: Int, pin: String) {
        prefs.edit()
            .putString("host", host.trim())
            .putString("port", port.toString())
            .putString("pin", pin.trim())
            .apply()
        reconnectJob?.cancel()
        reconnectAttempt = 0
        sessionServerName = null
        target = Target(host.trim(), port, pin.trim())
        _lastFeedback.value = null
        _connectionState.value = ConnectionState.Connecting
        socketClient.connect(host, port, pin)
    }

    fun disconnect() {
        target = null
        sessionServerName = null
        reconnectJob?.cancel()
        socketClient.disconnect()
        _connectionState.value = ConnectionState.Disconnected
        _lastFeedback.value = null
        scanForServers()
    }

    fun retryNow() {
        val t = target ?: return
        reconnectJob?.cancel()
        socketClient.connect(t.host, t.port, t.pin, _activeProfileId.value)
    }

    fun goBack() {
        socketClient.sendBack()
    }

    private fun showProfiles() {
        _profiles.value = savedProfiles.map { it.withLive(live) }
        loadImages(_profiles.value)
    }

    private fun loadImages(profiles: List<DeckProfile>) {
        val t = target ?: return
        val server = DeckSocketClient.buildUrl(t.host, t.port, "/") ?: return
        val ids = profiles.flatMap { p -> p.buttons.flatMap { it.imageIds } }.toSet()
        imageStore.keepOnly(ids)
        if (ids.isNotEmpty()) viewModelScope.launch { imageStore.ensure(ids, server) }
    }

    fun selectProfile(profileId: String) {
        _canGoBack.value = false
        _activeProfileId.value = profileId
        socketClient.sendSetProfile(profileId)
    }

    fun pressButton(item: DeckButtonItem) {
        if (_connectionState.value !is ConnectionState.Connected) return
        if (!socketClient.sendPress(_activeProfileId.value, item.id)) {
            _lastFeedback.value = false to "Not sent: connection lost"
        }
    }

    fun setLayoutPrefs(value: LayoutPrefs) {
        _layoutPrefs.value = value
        prefs.edit()
            .putString("layout_mode", value.mode.name)
            .putString("layout_pad", value.padSize.name)
            .putInt("layout_portrait_rows", value.portrait.rows)
            .putInt("layout_portrait_cols", value.portrait.cols)
            .putInt("layout_landscape_rows", value.landscape.rows)
            .putInt("layout_landscape_cols", value.landscape.cols)
            .apply()
    }

    private fun loadLayout(): LayoutPrefs {
        val d = LayoutPrefs()
        fun grid(prefix: String, def: Grid) = DeckLayout.clamp(
            Grid(prefs.getInt("${prefix}_rows", def.rows), prefs.getInt("${prefix}_cols", def.cols))
        )
        return LayoutPrefs(
            mode = runCatching { LayoutMode.valueOf(prefs.getString("layout_mode", d.mode.name)!!) }.getOrDefault(d.mode),
            padSize = runCatching { PadSize.valueOf(prefs.getString("layout_pad", d.padSize.name)!!) }.getOrDefault(d.padSize),
            portrait = grid("layout_portrait", d.portrait),
            landscape = grid("layout_landscape", d.landscape),
        )
    }

    fun toggleKeepScreenOn() {
        _keepScreenOn.value = !_keepScreenOn.value
        prefs.edit().putBoolean("keep_screen_on", _keepScreenOn.value).apply()
    }

    private fun scheduleReconnect(reason: String) {
        val t = target ?: return
        val name = sessionServerName ?: return
        reconnectAttempt++
        val waitMs = (1000L shl (reconnectAttempt - 1).coerceAtMost(4)).coerceAtMost(15_000L)
        _connectionState.value = ConnectionState.Reconnecting(name, reconnectAttempt, waitMs, reason)
        reconnectJob?.cancel()
        reconnectJob = viewModelScope.launch {
            delay(waitMs)
            socketClient.connect(t.host, t.port, t.pin, _activeProfileId.value)
        }
    }

    // ---------------------------------------------------------------- socket callbacks

    override fun onAuthenticated(serverName: String, profiles: List<DeckProfile>, activeProfileId: String) = onMain {
        if (target == null) return@onMain
        reconnectJob?.cancel()
        reconnectAttempt = 0
        sessionServerName = serverName
        _buttonStates.value = emptyMap() // the server re-sends current states after auth
        _buttonSteps.value = emptyMap()
        savedProfiles = profiles
        live = LiveInfo()
        _activeProfileId.value = activeProfileId
        _canGoBack.value = false
        _connectionState.value = ConnectionState.Connected(serverName)
        showProfiles()
    }

    override fun onProfilesUpdated(profiles: List<DeckProfile>, activeProfileId: String) = onMain {
        savedProfiles = profiles
        showProfiles()
        if (profiles.none { it.id == _activeProfileId.value }) {
            _activeProfileId.value = activeProfileId
        }
    }

    override fun onSetProfile(profileId: String, canGoBack: Boolean) = onMain {
        if (_profiles.value.any { it.id == profileId }) {
            _activeProfileId.value = profileId
            _canGoBack.value = canGoBack
        }
    }

    override fun onLive(live: LiveInfo) = onMain {
        this.live = live
        showProfiles()
    }

    override fun onButtonSteps(steps: Map<String, Int>) = onMain {
        _buttonSteps.value = _buttonSteps.value + steps
    }

    override fun onButtonStates(states: Map<String, Boolean?>) = onMain {
        val next = _buttonStates.value.toMutableMap()
        for ((key, value) in states) {
            if (value == null) next.remove(key) else next[key] = value
        }
        _buttonStates.value = next
    }

    override fun onActionResult(buttonId: String, ok: Boolean, message: String) = onMain {
        _lastFeedback.value = ok to message
    }

    override fun onAuthRejected(message: String) = onMain {
        reconnectJob?.cancel()
        target = null
        sessionServerName = null
        _connectionState.value = ConnectionState.Error(message)
    }

    override fun onConnectionLost(message: String) = onMain {
        if (target == null) return@onMain
        if (sessionServerName == null) {
            // Never got in: report it instead of retrying a wrong address forever.
            target = null
            _connectionState.value = ConnectionState.Error(message)
        } else {
            scheduleReconnect(message)
        }
    }

    override fun onCleared() {
        runCatching { connectivity?.unregisterNetworkCallback(networkCallback) }
        socketClient.disconnect()
        super.onCleared()
    }
}
