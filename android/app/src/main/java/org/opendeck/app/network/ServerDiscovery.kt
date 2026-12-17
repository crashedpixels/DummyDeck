package org.opendeck.app.network

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import org.opendeck.app.model.DiscoveredServer
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.SocketTimeoutException

object ServerDiscovery {
    private const val DISCOVERY_PORT = 42069

    suspend fun discover(timeoutMs: Int = 1800): List<DiscoveredServer> = withContext(Dispatchers.IO) {
        val found = linkedMapOf<String, DiscoveredServer>()
        val probe = JSONObject()
            .put("type", "opendeck_discover")
            .put("version", 1)
            .toString()
            .toByteArray(Charsets.UTF_8)

        runCatching {
            DatagramSocket().use { socket ->
                socket.broadcast = true
                socket.soTimeout = 400

                val broadcastAddr = InetAddress.getByName("255.255.255.255")
                socket.send(DatagramPacket(probe, probe.size, broadcastAddr, DISCOVERY_PORT))

                val deadline = System.currentTimeMillis() + timeoutMs
                val buffer = ByteArray(2048)
                while (System.currentTimeMillis() < deadline) {
                    try {
                        val packet = DatagramPacket(buffer, buffer.size)
                        socket.receive(packet)
                        val raw = String(packet.data, 0, packet.length, Charsets.UTF_8)
                        val json = JSONObject(raw)
                        if (json.optString("type") == "opendeck_announce") {
                            val host = packet.address.hostAddress ?: continue
                            val port = json.optInt("ws_port", 8765)
                            val key = "$host:$port"
                            found[key] = DiscoveredServer(
                                name = json.optString("name", host),
                                host = host,
                                wsPort = port,
                                wsPath = json.optString("ws_path", "/ws"),
                                requiresPin = json.optBoolean("requires_pin", true)
                            )
                        }
                    } catch (_: SocketTimeoutException) {
                        // Keep listening until deadline expires
                    }
                }
            }
        }
        found.values.toList()
    }
}
