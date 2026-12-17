package org.opendeck.app.network

import android.os.Build
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONObject
import org.opendeck.app.model.DeckJsonParser
import org.opendeck.app.model.DeckProfile
import java.util.concurrent.TimeUnit

class DeckSocketClient(
    private val listener: Listener
) {
    interface Listener {
        fun onAuthenticated(serverName: String, profiles: List<DeckProfile>, activeProfileId: String)
        fun onProfilesUpdated(profiles: List<DeckProfile>, activeProfileId: String)
        fun onSetProfile(profileId: String)
        fun onActionResult(buttonId: String, ok: Boolean, message: String)
        fun onDisconnected(reason: String)
        fun onError(message: String)
    }

    private val client = OkHttpClient.Builder()
        .pingInterval(15, TimeUnit.SECONDS)
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .build()

    private var webSocket: WebSocket? = null

    fun connect(host: String, port: Int, pin: String, wsPath: String = "/ws") {
        disconnect()
        val cleanHost = host.trim().removePrefix("ws://").removePrefix("wss://").substringBefore("/")
        val url = "ws://$cleanHost:$port$wsPath"
        val request = Request.Builder().url(url).build()

        webSocket = client.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                val auth = JSONObject()
                    .put("type", "auth")
                    .put("pin", pin.trim())
                    .put("device_name", "${Build.MANUFACTURER} ${Build.MODEL}")
                    .put("client_version", "1.0.0")
                webSocket.send(auth.toString())
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                handleMessage(text)
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                listener.onDisconnected(reason.ifBlank { "Closed ($code)" })
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                listener.onError(t.message ?: "Connection failed")
            }
        })
    }

    fun sendPress(profileId: String, buttonId: String) {
        val msg = JSONObject()
            .put("type", "press")
            .put("profile_id", profileId)
            .put("button_id", buttonId)
        webSocket?.send(msg.toString())
    }

    fun sendSetProfile(profileId: String) {
        val msg = JSONObject()
            .put("type", "set_profile")
            .put("profile_id", profileId)
        webSocket?.send(msg.toString())
    }

    fun disconnect() {
        webSocket?.close(1000, "User disconnected")
        webSocket = null
    }

    private fun handleMessage(raw: String) {
        runCatching {
            val json = JSONObject(raw)
            when (json.optString("type")) {
                "auth_ok" -> {
                    val profiles = DeckJsonParser.parseProfiles(json.optJSONArray("profiles"))
                    val active = json.optString("active_profile_id", profiles.firstOrNull()?.id ?: "default")
                    listener.onAuthenticated(
                        serverName = json.optString("server_name", "OpenDeck PC"),
                        profiles = profiles,
                        activeProfileId = active
                    )
                }
                "auth_error" -> {
                    listener.onError(json.optString("message", "Authentication failed"))
                }
                "profiles_updated" -> {
                    val profiles = DeckJsonParser.parseProfiles(json.optJSONArray("profiles"))
                    val active = json.optString("active_profile_id", profiles.firstOrNull()?.id ?: "default")
                    listener.onProfilesUpdated(profiles, active)
                }
                "set_profile" -> {
                    val pid = json.optString("profile_id")
                    if (pid.isNotBlank()) listener.onSetProfile(pid)
                }
                "action_result" -> {
                    listener.onActionResult(
                        buttonId = json.optString("button_id"),
                        ok = json.optBoolean("ok", false),
                        message = json.optString("message", "")
                    )
                }
            }
        }.onFailure {
            listener.onError("Malformed server message")
        }
    }
}
