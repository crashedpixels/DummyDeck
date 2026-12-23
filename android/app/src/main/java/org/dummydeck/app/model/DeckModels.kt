package org.dummydeck.app.model

import org.json.JSONArray
import org.json.JSONObject

data class DiscoveredServer(
    val name: String,
    val host: String,
    val wsPort: Int,
    val wsPath: String = "/ws",
    val requiresPin: Boolean = true
) {
    val displayAddress: String get() = "$host:$wsPort"
}

/** A full or partial look: partial looks (when on, cycle steps) leave nulls to inherit the pad's own. */
data class PadLook(
    val label: String? = null,
    val icon: String? = null,
    val colorHex: String? = null,
    val image: String? = null,
)

data class DeckButtonItem(
    val id: String,
    val row: Int,
    val col: Int,
    val label: String,
    val icon: String,
    val colorHex: String,
    val actionType: String,
    val image: String? = null,
    /** "fill" covers the whole pad; "icon" replaces the emoji. */
    val imageMode: String = "fill",
    val onLook: PadLook? = null,
    /** Looks of a cycle pad's steps, in order (empty for other pads). */
    val steps: List<PadLook> = emptyList(),
) {
    /** What the pad shows now: its own look, then the cycle step's, then "when on" if it's on. */
    fun lookFor(isOn: Boolean, step: Int?): PadLook {
        var look = PadLook(label, icon, colorHex, image)
        val stepLook = if (steps.isNotEmpty()) steps[(step ?: 0).mod(steps.size)] else null
        for (over in listOfNotNull(stepLook, if (isOn) onLook else null)) {
            look = PadLook(
                label = over.label ?: look.label,
                icon = over.icon ?: look.icon,
                colorHex = over.colorHex ?: look.colorHex,
                image = over.image ?: look.image,
            )
        }
        return look
    }

    /** This pad with "{battery}" and the like filled in, and the picture its app has for it (a song's cover). */
    fun withLive(live: LiveInfo, key: String): DeckButtonItem = copy(
        label = live.fill(label),
        image = image ?: live.images[key],
        onLook = onLook?.let { it.copy(label = it.label?.let(live::fill)) },
        steps = steps.map { it.copy(label = it.label?.let(live::fill)) },
    )

    /** Every image this pad may show. */
    val imageIds: Set<String>
        get() = (listOf(image, onLook?.image) + steps.map { it.image }).filterNotNull().toSet()
}

/** What the PC reports for labels and pictures right now. */
data class LiveInfo(
    val text: Map<String, String> = emptyMap(),
    /** "profileId/buttonId" to image id. */
    val images: Map<String, String> = emptyMap(),
) {
    /** "Pad {battery}" to "Pad 74%". Unknown names stay as they are. */
    fun fill(label: String): String =
        if ('{' !in label) label else TOKEN.replace(label) { text[it.groupValues[1]] ?: it.value }

    private companion object {
        val TOKEN = Regex("\\{([a-z]+(?::[\\w.]+)?)\\}")
    }
}

data class DeckProfile(
    val id: String,
    val name: String,
    val rows: Int,
    val cols: Int,
    val buttons: List<DeckButtonItem>,
    /** Folders open from a pad and aren't shown as tabs. */
    val folder: Boolean = false,
) {
    fun withLive(live: LiveInfo): DeckProfile = copy(buttons = buttons.map { it.withLive(live, "$id/${it.id}") })

    fun buttonAt(row: Int, col: Int): DeckButtonItem? =
        buttons.firstOrNull { it.row == row && it.col == col }
}

sealed interface ConnectionState {
    data object Disconnected : ConnectionState
    data object Connecting : ConnectionState
    data class Connected(val serverName: String) : ConnectionState

    /** The link dropped after a successful session; the deck stays visible while we retry. */
    data class Reconnecting(
        val serverName: String,
        val attempt: Int,
        val retryInMs: Long,
        val lastError: String
    ) : ConnectionState

    data class Error(val message: String) : ConnectionState
}

object DeckJsonParser {
    /** Server image ids: 16 hex digits and an image extension (also keeps paths out of URLs). */
    val IMAGE_ID = Regex("^[0-9a-f]{16}\\.(png|jpg|webp|gif)$")

    private fun parseLook(o: JSONObject): PadLook = PadLook(
        label = o.optString("label").ifEmpty { null },
        icon = o.optString("icon").ifEmpty { null },
        colorHex = o.optString("color").ifEmpty { null },
        image = o.optString("image").takeIf { IMAGE_ID.matches(it) },
    )

    fun parseLive(o: JSONObject): LiveInfo {
        fun strings(obj: JSONObject?): Map<String, String> =
            obj?.keys()?.asSequence()?.associateWith { obj.optString(it) } ?: emptyMap()
        return LiveInfo(strings(o.optJSONObject("text")), strings(o.optJSONObject("images")).filterValues { IMAGE_ID.matches(it) })
    }

    /** {"p/b": 2} -> map of cycle pads' next step. */
    fun parseSteps(obj: JSONObject?): Map<String, Int> {
        if (obj == null) return emptyMap()
        return obj.keys().asSequence().associateWith { obj.optInt(it, 0) }
    }

    /** {"p/b": true, "p/c": null} -> map; JSON null means the state is no longer known. */
    fun parseStates(obj: JSONObject?): Map<String, Boolean?> {
        if (obj == null) return emptyMap()
        val out = mutableMapOf<String, Boolean?>()
        for (key in obj.keys()) {
            out[key] = if (obj.isNull(key)) null else obj.optBoolean(key)
        }
        return out
    }

    fun parseProfiles(array: JSONArray?): List<DeckProfile> {
        if (array == null) return emptyList()
        val result = mutableListOf<DeckProfile>()
        for (i in 0 until array.length()) {
            val obj = array.optJSONObject(i) ?: continue
            val rows = obj.optInt("rows", 3).coerceIn(1, 8)
            val cols = obj.optInt("cols", 4).coerceIn(1, 10)
            val buttonsJson = obj.optJSONArray("buttons") ?: JSONArray()
            val buttons = mutableListOf<DeckButtonItem>()
            for (j in 0 until buttonsJson.length()) {
                val b = buttonsJson.optJSONObject(j) ?: continue
                val actionObj = b.optJSONObject("action") ?: JSONObject()
                val stepsJson = if (actionObj.optString("type") == "cycle") actionObj.optJSONArray("steps") else null
                val steps = (0 until (stepsJson?.length() ?: 0)).mapNotNull { k -> stepsJson?.optJSONObject(k)?.let(::parseLook) }
                val row = b.optInt("row", 0)
                val col = b.optInt("col", 0)
                if (row !in 0 until rows || col !in 0 until cols) continue
                buttons.add(
                    DeckButtonItem(
                        id = b.optString("id", "btn_$j"),
                        row = row,
                        col = col,
                        label = b.optString("label", ""),
                        icon = b.optString("icon", ""),
                        colorHex = b.optString("color", "#334155"),
                        actionType = actionObj.optString("type", ""),
                        image = b.optString("image").takeIf { IMAGE_ID.matches(it) },
                        imageMode = if (b.optString("image_mode") == "icon") "icon" else "fill",
                        onLook = b.optJSONObject("on")?.let(::parseLook),
                        steps = steps,
                    )
                )
            }
            result.add(
                DeckProfile(
                    id = obj.optString("id", "default"),
                    name = obj.optString("name", "Deck"),
                    rows = rows,
                    cols = cols,
                    buttons = buttons,
                    folder = obj.optBoolean("folder", false),
                )
            )
        }
        return result
    }
}
