package org.dummydeck.app

import org.json.JSONArray
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import org.dummydeck.app.model.DeckJsonParser
import org.dummydeck.app.model.PadLook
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
    fun parsesImagesLooksCyclesAndFolders() {
        val json = JSONArray(
            """[{"id":"p","rows":1,"cols":3,"buttons":[
                 {"id":"img","row":0,"col":0,"label":"Watch","image":"0123456789abcdef.webp","image_mode":"fill","action":{"type":"url"}},
                 {"id":"mic","row":0,"col":1,"label":"Mic","icon":"🎙️","color":"#EF4444",
                  "on":{"label":"Muted","color":"#475569"},"action":{"type":"obs","op":"mute"}},
                 {"id":"cyc","row":0,"col":2,"label":"Scenes","icon":"🎬","action":{"type":"cycle","steps":[
                    {"label":"A","action":{"type":"delay"}},{"icon":"🅱️","image":"../../evil.png","action":{"type":"delay"}}]}}]},
               {"id":"f","rows":1,"cols":1,"folder":true,"buttons":[]}]"""
        )
        val (page, folder) = DeckJsonParser.parseProfiles(json)
        val (img, mic, cyc) = page.buttons
        assertEquals("0123456789abcdef.webp", img.image)
        assertEquals("fill", img.imageMode)
        assertEquals(setOf("0123456789abcdef.webp"), img.imageIds)
        // "When on" overrides only what it sets.
        assertEquals(PadLook("Mic", "🎙️", "#EF4444", null), mic.lookFor(isOn = false, step = null))
        assertEquals(PadLook("Muted", "🎙️", "#475569", null), mic.lookFor(isOn = true, step = null))
        // Cycle steps: step looks inherit the pad's, unsafe image ids are dropped, steps wrap around.
        assertEquals(PadLook("A", "🎬", "#334155", null), cyc.lookFor(false, 0))
        assertEquals(PadLook("Scenes", "🅱️", "#334155", null), cyc.lookFor(false, 1))
        assertEquals("A", cyc.lookFor(false, 2).label)
        assertEquals(true, folder.folder)
        assertEquals(false, page.folder)
        assertEquals(mapOf("p/cyc" to 1), DeckJsonParser.parseSteps(org.json.JSONObject("""{"p/cyc":1}""")))
    }

    @Test
    fun fillsInLiveTextAndPictures() {
        val profile = DeckJsonParser.parseProfiles(JSONArray(
            """[{"id":"p","rows":1,"cols":2,"buttons":[
                 {"id":"a","row":0,"col":0,"label":"Pad {battery} {what}","on":{"label":"{ha:sensor.temp_1}"},"action":{"type":"dummypsc"}},
                 {"id":"b","row":0,"col":1,"label":"Own","image":"0123456789abcdef.png","action":{"type":"music"}}]}]"""
        )).single()
        val live = DeckJsonParser.parseLive(org.json.JSONObject(
            """{"text":{"battery":"74%","ha:sensor.temp_1":"21 $ °C"},"images":{"p/a":"aaaaaaaaaaaaaaaa.jpg","p/b":"bbbbbbbbbbbbbbbb.jpg","p/c":"../x"}}"""
        ))
        assertEquals(setOf("p/a", "p/b"), live.images.keys)
        val (a, b) = profile.withLive(live).buttons
        assertEquals("Pad 74% {what}", a.label)
        assertEquals("21 $ °C", a.onLook?.label)
        assertEquals("aaaaaaaaaaaaaaaa.jpg", a.image)
        assertEquals("0123456789abcdef.png", b.image) // the pad's own picture wins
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
