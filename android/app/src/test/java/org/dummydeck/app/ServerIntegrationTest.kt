package org.dummydeck.app

import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.dummydeck.app.model.DeckProfile
import org.dummydeck.app.network.DeckSocketClient
import java.io.File
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit

/**
 * Runs the app's real WebSocket client (OkHttp) against the real Python server
 * from ../desktop. This is the path that was broken by the handshake GUID typo.
 */
class ServerIntegrationTest {
    private val pin = "246810"
    private lateinit var dir: File
    private var server: Process? = null
    private var port = 0
    private val events = LinkedBlockingQueue<String>()

    private val listener = object : DeckSocketClient.Listener {
        override fun onAuthenticated(serverName: String, profiles: List<DeckProfile>, activeProfileId: String) {
            events.add("auth:$serverName:${profiles.map { it.id }}:$activeProfileId")
        }
        override fun onProfilesUpdated(profiles: List<DeckProfile>, activeProfileId: String) {
            events.add("profiles:${profiles.map { it.id }}")
        }
        override fun onSetProfile(profileId: String, canGoBack: Boolean) { events.add("page:$profileId" + if (canGoBack) ":back" else "") }
        override fun onButtonSteps(steps: Map<String, Int>) { events.add("steps:$steps") }
        override fun onLive(live: org.dummydeck.app.model.LiveInfo) { events.add("live:${live.text}") }
        override fun onButtonStates(states: Map<String, Boolean?>) { events.add("states:$states") }
        override fun onActionResult(buttonId: String, ok: Boolean, message: String) {
            events.add("result:$buttonId:$ok:$message")
        }
        override fun onAuthRejected(message: String) { events.add("rejected:$message") }
        override fun onConnectionLost(message: String) { events.add("lost") }
    }

    private fun next(): String = events.poll(10, TimeUnit.SECONDS) ?: error("no event; server log:\n" + File(dir, "log").readText())

    private fun startServer() {
        val script = listOf(File("../../desktop"), File("../desktop")).first { it.isDirectory }
            .resolve("dummydeck_server.py").canonicalFile
        server = ProcessBuilder(
            "python3", script.path, "--host", "127.0.0.1", "--port", "$port",
            "--discovery-port", "0", "--config", File(dir, "config.json").path,
            "--profiles", File(dir, "profiles.json").path
        ).redirectErrorStream(true).redirectOutput(File(dir, "log")).start()
        repeat(100) {
            if (runCatching { Socket("127.0.0.1", port).close() }.isSuccess) return
            Thread.sleep(100)
        }
        error("server did not start: " + File(dir, "log").readText())
    }

    @Before
    fun setUp() {
        dir = createTempDir("dummydeck")
        port = ServerSocket(0).use { it.localPort }
        File(dir, "config.json").writeText("""{"server_name":"Test-PC","pin":"$pin"}""")
        File(dir, "profiles.json").writeText(
            """[{"id":"main","name":"Main","rows":1,"cols":2,"buttons":[
                 {"id":"go","row":0,"col":0,"label":"Go","action":{"type":"page","value":"two"}},
                 {"id":"wait","row":0,"col":1,"label":"Wait","action":{"type":"delay","value":5}}]},
                {"id":"two","name":"Two","rows":1,"cols":2,"buttons":[
                 {"id":"open","row":0,"col":0,"label":"Open","action":{"type":"folder","value":"box"}}]},
                {"id":"box","name":"Box","folder":true,"rows":1,"cols":1,"buttons":[]}]"""
        )
        startServer()
    }

    @After
    fun tearDown() {
        server?.destroy()
        dir.deleteRecursively()
    }

    @Test
    fun pairPressSwitchPageAndSurviveServerRestart() {
        val client = DeckSocketClient(listener)
        client.connect("127.0.0.1", port, pin)
        assertEquals("auth:Test-PC:[main, two, box]:main", next())

        assertTrue(client.sendPress("main", "wait"))
        assertEquals("result:wait:true:Waited 5ms", next())

        client.sendPress("main", "go")
        assertEquals("page:two", next())
        assertTrue(next().startsWith("result:go:true"))

        server!!.destroy()
        server!!.waitFor()
        assertEquals("lost", next())

        startServer()
        client.connect("127.0.0.1", port, pin, activeProfileId = "two")
        assertEquals("auth:Test-PC:[main, two, box]:two", next())

        // Folders: opening one offers Back; the phone's Back returns to the page.
        client.sendPress("two", "open")
        assertEquals("page:box:back", next())
        assertTrue(next().startsWith("result:open:true"))
        client.sendBack()
        assertEquals("page:two", next())
        client.disconnect()
    }

    @Test
    fun wrongPinIsRejectedNotRetried() {
        val client = DeckSocketClient(listener)
        client.connect("127.0.0.1", port, "000000")
        assertEquals("rejected:Invalid pairing PIN", next())
        assertFalse(events.poll(1, TimeUnit.SECONDS)?.startsWith("lost") ?: false)
    }
}
