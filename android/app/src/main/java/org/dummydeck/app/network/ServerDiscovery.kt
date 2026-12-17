package org.dummydeck.app.network

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import org.dummydeck.app.model.DiscoveredServer
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.Inet4Address
import java.net.InetAddress
import java.net.NetworkInterface
import java.net.SocketTimeoutException

object ServerDiscovery {
    private const val DISCOVERY_PORT = 42069

    /**
     * Some routers and phones drop the all-ones broadcast (255.255.255.255),
     * so probes also go to each Wi-Fi/Ethernet subnet's own broadcast address.
     */
    private fun broadcastTargets(): Set<InetAddress> {
        val targets = linkedSetOf<InetAddress>(InetAddress.getByName("255.255.255.255"))
        runCatching {
            NetworkInterface.getNetworkInterfaces()?.toList().orEmpty()
                .filter { it.isUp && !it.isLoopback }
                .flatMap { it.interfaceAddresses }
                .filter { it.address is Inet4Address }
                .mapNotNullTo(targets) { it.broadcast }
        }
        return targets
    }

    suspend fun discover(timeoutMs: Int = 2000): List<DiscoveredServer> = withContext(Dispatchers.IO) {
        val found = linkedMapOf<String, DiscoveredServer>()
        val probe = JSONObject()
            .put("type", "dummydeck_discover")
            .put("version", 1)
            .toString()
            .toByteArray(Charsets.UTF_8)

        runCatching {
            DatagramSocket().use { socket ->
                socket.broadcast = true
                socket.soTimeout = 300
                val targets = broadcastTargets()
                fun sendProbes() = targets.forEach { addr ->
                    runCatching { socket.send(DatagramPacket(probe, probe.size, addr, DISCOVERY_PORT)) }
                }

                sendProbes()
                val start = System.currentTimeMillis()
                var resent = false
                val buffer = ByteArray(2048)
                while (System.currentTimeMillis() - start < timeoutMs) {
                    if (!resent && System.currentTimeMillis() - start > timeoutMs / 3) {
                        sendProbes() // UDP is lossy on busy Wi-Fi; try once more.
                        resent = true
                    }
                    try {
                        val packet = DatagramPacket(buffer, buffer.size)
                        socket.receive(packet)
                        val json = runCatching {
                            JSONObject(String(packet.data, 0, packet.length, Charsets.UTF_8))
                        }.getOrNull() ?: continue
                        if (json.optString("type") != "dummydeck_announce") continue
                        val host = packet.address.hostAddress ?: continue
                        val port = json.optInt("ws_port", 8790)
                        found["$host:$port"] = DiscoveredServer(
                            name = json.optString("name", host),
                            host = host,
                            wsPort = port,
                            wsPath = json.optString("ws_path", "/ws"),
                            requiresPin = json.optBoolean("requires_pin", true)
                        )
                    } catch (_: SocketTimeoutException) {
                        // keep listening until the deadline
                    }
                }
            }
        }
        found.values.toList()
    }
}
