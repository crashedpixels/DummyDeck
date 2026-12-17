package org.dummydeck.app

import org.json.JSONArray
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import org.dummydeck.app.model.DeckJsonParser
import org.dummydeck.app.network.DeckSocketClient

class DeckModelsTest {
    @Test
    fun parsesProfilesAndDropsOutOfGridButtons() {
        val json = JSONArray(
            """[{"id":"p","name":"Main","rows":2,"cols":2,"buttons":[
                 {"id":"a","row":1,"col":1,"label":"A","icon":"🎙️","color":"#EF4444","action":{"type":"hotkey"}},
                 {"id":"b","row":5,"col":0,"label":"off-grid","action":{"type":"url"}}]},
                {"id":"q","rows":99,"cols":0}]"""
        )
        val profiles = DeckJsonParser.parseProfiles(json)
        assertEquals(2, profiles.size)
        assertEquals(listOf("a"), profiles[0].buttons.map { it.id })
        assertEquals("hotkey", profiles[0].buttonAt(1, 1)?.actionType)
        assertNull(profiles[0].buttonAt(0, 0))
        assertEquals(8, profiles[1].rows) // clamped
        assertEquals(1, profiles[1].cols)
    }

    @Test
    fun parsesButtonStates() {
        val states = DeckJsonParser.parseStates(org.json.JSONObject("""{"p/a": true, "p/b": false, "p/c": null}"""))
        assertEquals(mapOf("p/a" to true, "p/b" to false, "p/c" to null), states)
        assertEquals(emptyMap<String, Boolean?>(), DeckJsonParser.parseStates(null))
    }

    @Test
    fun buildsUrlsFromWhatPeopleType() {
        fun url(h: String, p: Int = 8790) = DeckSocketClient.buildUrl(h, p)?.toString()
        assertEquals("http://192.168.1.5:8790/ws", url("192.168.1.5"))
        assertEquals("http://192.168.1.5:9000/ws", url("192.168.1.5:9000"))
        assertEquals("http://pc.local:8790/ws", url("ws://pc.local:8790/ws"))
        assertEquals("http://[fe80::1]:8790/ws", url("fe80::1"))
        assertEquals("http://[fe80::1]:9001/ws", url("[fe80::1]:9001"))
        assertNull(url(""))
        assertNull(url("pc", 70000))
    }
}
