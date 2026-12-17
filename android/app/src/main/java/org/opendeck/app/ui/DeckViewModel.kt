package org.opendeck.app.ui

import android.app.Application
import android.content.Context
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import org.opendeck.app.model.ConnectionState
import org.opendeck.app.model.DeckButtonItem
import org.opendeck.app.model.DeckProfile
import org.opendeck.app.model.DiscoveredServer
import org.opendeck.app.network.DeckSocketClient
import org.opendeck.app.network.ServerDiscovery

class DeckViewModel(application: Application) : AndroidViewModel(application), DeckSocketClient.Listener {
    private val prefs = application.getSharedPreferences("opendeck_prefs", Context.MODE_PRIVATE)
    private val socketClient = DeckSocketClient(this)

    private val _connectionState = MutableStateFlow<ConnectionState>(ConnectionState.Disconnected)
    val connectionState: StateFlow<ConnectionState> = _connectionState.asStateFlow()

    private val _discoveredServers = MutableStateFlow<List<DiscoveredServer>>(emptyList())
    val discoveredServers: StateFlow<List<DiscoveredServer>> = _discoveredServers.asStateFlow()

    private val _isScanning = MutableStateFlow(false)
    val isScanning: StateFlow<Boolean> = _isScanning.asStateFlow()

    private val _profiles = MutableStateFlow<List<DeckProfile>>(emptyList())
    val profiles: StateFlow<List<DeckProfile>> = _profiles.asStateFlow()

    private val _activeProfileId = MutableStateFlow("default")
    val activeProfileId: StateFlow<String> = _activeProfileId.asStateFlow()

    private val _lastFeedback = MutableStateFlow<Pair<Boolean, String>?>(null)
    val lastFeedback: StateFlow<Pair<Boolean, String>?> = _lastFeedback.asStateFlow()

    private val _keepScreenOn = MutableStateFlow(true)
    val keepScreenOn: StateFlow<Boolean> = _keepScreenOn.asStateFlow()

    val savedHost: String get() = prefs.getString("host", "") ?: ""
    val savedPort: String get() = prefs.getString("port", "8765") ?: "8765"
    val savedPin: String get() = prefs.getString("pin", "") ?: ""

    init {
        scanForServers()
    }

    fun scanForServers() {
        viewModelScope.launch {
            _isScanning.value = true
            _discoveredServers.value = ServerDiscovery.discover()
            _isScanning.value = false
        }
    }

    fun connect(host: String, port: Int, pin: String) {
        prefs.edit()
            .putString("host", host.trim())
            .putString("port", port.toString())
            .putString("pin", pin.trim())
            .apply()
        _lastFeedback.value = null
        _connectionState.value = ConnectionState.Connecting
        socketClient.connect(host, port, pin)
    }

    fun disconnect() {
        socketClient.disconnect()
        _connectionState.value = ConnectionState.Disconnected
        _lastFeedback.value = null
    }

    fun selectProfile(profileId: String) {
        _activeProfileId.value = profileId
        socketClient.sendSetProfile(profileId)
    }

    fun pressButton(item: DeckButtonItem) {
        socketClient.sendPress(_activeProfileId.value, item.id)
    }

    fun toggleKeepScreenOn() {
        _keepScreenOn.value = !_keepScreenOn.value
    }

    override fun onAuthenticated(serverName: String, profiles: List<DeckProfile>, activeProfileId: String) {
        _profiles.value = profiles
        _activeProfileId.value = activeProfileId
        _connectionState.value = ConnectionState.Connected(serverName)
    }

    override fun onProfilesUpdated(profiles: List<DeckProfile>, activeProfileId: String) {
        _profiles.value = profiles
        if (profiles.none { it.id == _activeProfileId.value }) {
            _activeProfileId.value = activeProfileId
        }
    }

    override fun onSetProfile(profileId: String) {
        if (_profiles.value.any { it.id == profileId }) {
            _activeProfileId.value = profileId
        }
    }

    override fun onActionResult(buttonId: String, ok: Boolean, message: String) {
        _lastFeedback.value = ok to message
    }

    override fun onDisconnected(reason: String) {
        _connectionState.value = ConnectionState.Disconnected
    }

    override fun onError(message: String) {
        _connectionState.value = ConnectionState.Error(message)
    }

    override fun onCleared() {
        socketClient.disconnect()
        super.onCleared()
    }
}
