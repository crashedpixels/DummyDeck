package org.dummydeck.app.network

import android.os.Build
import okhttp3.HttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONObject
import org.dummydeck.app.BuildConfig
import org.dummydeck.app.model.DeckJsonParser
import org.dummydeck.app.model.DeckProfile
import org.dummydeck.app.model.LiveInfo
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

/**
 * One WebSocket session at a time. Every connect() starts a new "generation";
 * callbacks from older sockets are ignored, so a late close from a previous
 * connection can never knock the current one offline.
 *
 * Callbacks arrive on OkHttp threads.
 */
class DeckSocketClient(
    private val listener: Listener
) {
    interface Listener {
        fun onAuthenticated(serverName: String, profiles: List<DeckProfile>, activeProfileId: String)
        fun onProfilesUpdated(profiles: List<DeckProfile>, activeProfileId: String)
        fun onSetProfile(profileId: String, canGoBack: Boolean)
        fun onActionResult(buttonId: String, ok: Boolean, message: String)

        /** Live on/off state of app-linked buttons, keyed "profileId/buttonId"; null = unknown. */
        fun onButtonStates(states: Map<String, Boolean?>)

        /** Which step each cycle pad runs next, keyed "profileId/buttonId". */
        fun onButtonSteps(steps: Map<String, Int>)

        /** Live text and pictures for pads; each one replaces the last. */
        fun onLive(live: LiveInfo)

        /** Wrong PIN or locked out. Retrying automatically would only make it worse. */
        fun onAuthRejected(message: String)

        /** Network failure or server went away. Safe to retry. */
        fun onConnectionLost(message: String)
    }

    private val client = OkHttpClient.Builder()
        .pingInterval(10, TimeUnit.SECONDS)
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .build()

    private val generation = AtomicInteger(0)

    @Volatile
    private var webSocket: WebSocket? = null

    fun connect(host: String, port: Int, pin: String, activeProfileId: String? = null, wsPath: String = "/ws") {
        disconnect()
        val gen = generation.incrementAndGet()
        val url = buildUrl(host, port, wsPath)
        if (url == null) {
            listener.onAuthRejected("Invalid address: $host")
            return
        }
        val request = Request.Builder().url(url).build()

        webSocket = client.newWebSocket(request, object : WebSocketListener() {
            private fun current() = gen == generation.get()

            override fun onOpen(webSocket: WebSocket, response: Response) {
                if (!current()) return
                val auth = JSONObject()
                    .put("type", "auth")
                    .put("pin", pin.trim())
                    .put("device_name", "${Build.MANUFACTURER} ${Build.MODEL}")
                    .put("client_version", BuildConfig.VERSION_NAME)
                if (!activeProfileId.isNullOrBlank()) auth.put("active_profile_id", activeProfileId)
                webSocket.send(auth.toString())
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                if (!current()) return
                handleMessage(gen, text)
            }

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                webSocket.close(1000, null)
                if (!current()) return
                generation.incrementAndGet()
                listener.onConnectionLost(reason.ifBlank { "Server closed the connection ($code)" })
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                if (!current()) return
                generation.incrementAndGet()
                val msg = when {
                    response != null && response.code != 101 ->
                        "Server refused the connection (HTTP ${response.code})"
                    else -> t.message ?: "Connection failed"
                }
                listener.onConnectionLost(msg)
            }
        })
    }

    fun sendPress(profileId: String, buttonId: String): Boolean {
        val msg = JSONObject()
            .put("type", "press")
            .put("profile_id", profileId)
            .put("button_id", buttonId)
        return webSocket?.send(msg.toString()) ?: false
    }

    fun sendSetProfile(profileId: String) {
        val msg = JSONObject()
            .put("type", "set_profile")
            .put("profile_id", profileId)
        webSocket?.send(msg.toString())
    }

    /** Leave the current folder (the server keeps the trail). */
    fun sendBack() {
        webSocket?.send(JSONObject().put("type", "back").toString())
    }

    /** Close the current socket. Its callbacks are ignored from here on. */
    fun disconnect() {
        generation.incrementAndGet()
        webSocket?.close(1000, "User disconnected")
        webSocket = null
    }

    private fun handleMessage(gen: Int, raw: String) {
        val json = runCatching { JSONObject(raw) }.getOrNull() ?: return
        when (json.optString("type")) {
            "auth_ok" -> {
                val profiles = DeckJsonParser.parseProfiles(json.optJSONArray("profiles"))
                val active = json.optString("active_profile_id", profiles.firstOrNull()?.id ?: "default")
                listener.onAuthenticated(
                    serverName = json.optString("server_name", "DummyDeck PC"),
                    profiles = profiles,
                    activeProfileId = active
                )
            }
            "auth_error" -> {
                // Stop listening to this socket: the server is about to close it.
                generation.compareAndSet(gen, gen + 1)
                webSocket?.close(1000, null)
                webSocket = null
                listener.onAuthRejected(json.optString("message", "Authentication failed"))
            }
            "profiles_updated" -> {
                val profiles = DeckJsonParser.parseProfiles(json.optJSONArray("profiles"))
                val active = json.optString("active_profile_id", profiles.firstOrNull()?.id ?: "default")
                listener.onProfilesUpdated(profiles, active)
            }
            "set_profile" -> {
                val pid = json.optString("profile_id")
                if (pid.isNotBlank()) listener.onSetProfile(pid, json.optBoolean("can_go_back", false))
            }
            "button_steps" -> listener.onButtonSteps(DeckJsonParser.parseSteps(json.optJSONObject("steps")))
            "live" -> listener.onLive(DeckJsonParser.parseLive(json))
            "button_states" -> listener.onButtonStates(DeckJsonParser.parseStates(json.optJSONObject("states")))
            "action_result" -> {
                listener.onActionResult(
                    buttonId = json.optString("button_id"),
                    ok = json.optBoolean("ok", false),
                    message = json.optString("message", "")
                )
            }
        }
    }

    companion object {
        /**
         * Accepts "192.168.1.5", "192.168.1.5:9000", "ws://pc.local:8790/ws", "fe80::1" or "[fe80::1]:8790".
         * A port inside [host] wins over [port]. Returns null for unusable input.
         */
        fun buildUrl(host: String, port: Int, wsPath: String = "/ws"): HttpUrl? {
            var h = host.trim()
                .removePrefix("ws://").removePrefix("wss://")
                .removePrefix("http://").removePrefix("https://")
                .substringBefore("/")
            var p = port
            when {
                h.startsWith("[") && h.contains("]") -> {
                    val after = h.substringAfter("]")
                    after.removePrefix(":").toIntOrNull()?.let { p = it }
                    h = h.substring(1, h.indexOf("]"))
                }
                h.count { it == ':' } == 1 -> {
                    h.substringAfter(":").toIntOrNull()?.let { p = it }
                    h = h.substringBefore(":")
                }
            }
            if (h.isBlank() || p !in 1..65535) return null
            return runCatching {
                HttpUrl.Builder().scheme("http").host(h).port(p).encodedPath(wsPath).build()
            }.getOrNull()
        }
    }
}
